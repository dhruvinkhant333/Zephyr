import json

from PySide6.QtCore import QObject, Signal

from leoworld_control_center.core.process import AsyncCommandRunner, CommandResult
from leoworld_control_center.models.diagnostics import NetworkStatus, TailscalePeer

MINECRAFT_PORT = 25565


def parse_tailscale_version(output: str) -> str:
    """Return the primary version token from `tailscale version`."""
    for line in output.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return "unavailable"


def parse_tailscale_status_json(output: str) -> dict[str, object]:
    """Parse `tailscale status --json` while discarding keys, URLs, and endpoints."""
    if not output.strip():
        return {}

    try:
        payload = json.loads(output)
    except ValueError:
        return {}

    if not isinstance(payload, dict):
        return {}

    self_info = payload.get("Self")
    if not isinstance(self_info, dict):
        self_info = {}

    raw_ips = payload.get("TailscaleIPs") or self_info.get("TailscaleIPs") or []
    tailscale_ips = tuple(str(ip) for ip in raw_ips if isinstance(ip, str))

    dns_name = str(self_info.get("DNSName", "") or "").rstrip(".")

    peers: list[TailscalePeer] = []
    raw_peers = payload.get("Peer")
    if isinstance(raw_peers, dict):
        for peer in raw_peers.values():
            if not isinstance(peer, dict):
                continue
            peer_ips = tuple(
                str(ip)
                for ip in (peer.get("TailscaleIPs") or [])
                if isinstance(ip, str)
            )
            peers.append(
                TailscalePeer(
                    hostname=str(peer.get("HostName", "") or "unknown"),
                    dns_name=str(peer.get("DNSName", "") or "").rstrip("."),
                    os_name=str(peer.get("OS", "") or "unknown"),
                    tailscale_ips=peer_ips,
                    online=bool(peer.get("Online", False)),
                )
            )

    peers.sort(key=lambda item: (not item.online, item.hostname.lower()))

    return {
        "backend_state": str(payload.get("BackendState", "unknown") or "unknown"),
        "tun_active": bool(payload.get("TUN", False)),
        "tailscale_ips": tailscale_ips,
        "self_hostname": str(self_info.get("HostName", "") or ""),
        "self_dns_name": dns_name,
        "self_os": str(self_info.get("OS", "") or ""),
        "online": (
            bool(self_info.get("Online"))
            if "Online" in self_info
            else None
        ),
        "relay": str(self_info.get("Relay", "") or ""),
        "peers": tuple(peers),
    }


def _normalize_ss_addr(raw_addr: str) -> str:
    if raw_addr.startswith("[::ffff:") and "]:" in raw_addr:
        host, port = raw_addr[8:].split("]:", 1)
        return f"{host}:{port}"
    return raw_addr


def parse_ss_listening(output: str) -> tuple[bool, tuple[str, ...]]:
    """Parse `ss -H -ltn sport = :25565` output into (listening, bind_addresses)."""
    addresses: list[str] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        # ss -H -ltn columns: State Recv-Q Send-Q Local_Address:Port Peer_Address:Port
        if len(parts) >= 4 and parts[0].upper() == "LISTEN":
            addr = _normalize_ss_addr(parts[3])
            if addr not in addresses:
                addresses.append(addr)
    return bool(addresses), tuple(addresses)


def _extract_host(addr: str) -> str:
    if addr.startswith("[") and "]:" in addr:
        return addr[1:].split("]:", 1)[0]
    if ":" in addr:
        return addr.rsplit(":", 1)[0]
    return addr


def _is_loopback_host(host: str) -> bool:
    return host == "::1" or host == "localhost" or host.startswith("127.")


def assess_remote_reachability(
    listening: bool | None,
    bind_addresses: tuple[str, ...],
    tailscale_running: bool,
    tailscale_ips: tuple[str, ...] = (),
) -> tuple[bool | None, str]:
    """Distinguish local loopback listening from remote Tailscale reachability."""
    if listening is None:
        return None, "Unable to inspect local listener."
    if not listening:
        return (
            False,
            "Server is not listening on port 25565; remote clients cannot connect.",
        )

    hosts = [_extract_host(addr) for addr in bind_addresses if addr]
    if hosts and all(_is_loopback_host(host) for host in hosts):
        return (
            False,
            "Bound to loopback only (127.0.0.1); local connections work, "
            "but remote Tailscale peers cannot reach port 25565 directly.",
        )

    if any(
        host in {"0.0.0.0", "::", "*"} or host in tailscale_ips
        for host in hosts
    ):
        if tailscale_running:
            return (
                True,
                "Listening on non-loopback interface; remote Tailscale reachability "
                "depends on firewall rules and tailnet ACLs.",
            )
        return (
            False,
            "Listening on non-loopback interface, but Tailscale is not running.",
        )

    return (
        None,
        "Listening on a custom interface; verify tailnet routing and firewall rules.",
    )


class NetworkService(QObject):
    """Read-only Tailscale and local Minecraft listener diagnostics."""

    network_received = Signal(object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._runner = AsyncCommandRunner(self)
        self._in_flight = False

    @property
    def has_running_processes(self) -> bool:
        return self._runner.has_running_processes

    def refresh(self) -> bool:
        if self._in_flight:
            return False

        self._in_flight = True
        pending: dict[str, CommandResult | None] = {
            "version": None,
            "status": None,
            "ss": None,
        }
        remaining = 3

        def maybe_finish() -> None:
            nonlocal remaining
            remaining -= 1
            if remaining > 0:
                return

            self._in_flight = False
            ver_res = pending["version"]
            status_res = pending["status"]
            ss_res = pending["ss"]

            installed = bool(ver_res and ver_res.succeeded)
            version_str = (
                parse_tailscale_version(ver_res.stdout)
                if ver_res and ver_res.succeeded
                else "unavailable"
            )

            ts_data = (
                parse_tailscale_status_json(status_res.stdout)
                if status_res and status_res.succeeded
                else {}
            )
            backend_state = str(ts_data.get("backend_state", "unknown"))
            running = bool(
                installed
                and status_res is not None
                and status_res.succeeded
                and backend_state.lower() == "running"
            )

            listening: bool | None = None
            bind_addrs: tuple[str, ...] = ()
            if ss_res and ss_res.succeeded:
                listening, bind_addrs = parse_ss_listening(ss_res.stdout)

            errors = []
            if ver_res and not ver_res.succeeded:
                errors.append(ver_res.stderr.strip())
            elif status_res and not status_res.succeeded:
                errors.append(status_res.stderr.strip())
            if ss_res and not ss_res.succeeded:
                errors.append(ss_res.stderr.strip())

            ts_ips = ts_data.get("tailscale_ips", ())
            remote_reachable, reachability_summary = assess_remote_reachability(
                listening=listening,
                bind_addresses=bind_addrs,
                tailscale_running=running,
                tailscale_ips=ts_ips,  # type: ignore[arg-type]
            )

            network_status = NetworkStatus(
                tailscale_installed=installed,
                tailscale_running=running,
                tailscale_version=version_str,
                backend_state=(
                    backend_state
                    if ts_data
                    else ("not installed" if not installed else "unavailable")
                ),
                tun_active=bool(ts_data.get("tun_active", False)),
                self_hostname=str(ts_data.get("self_hostname", "")),
                self_dns_name=str(ts_data.get("self_dns_name", "")),
                self_os=str(ts_data.get("self_os", "")),
                tailscale_ips=ts_ips,  # type: ignore[arg-type]
                online=ts_data.get("online"),  # type: ignore[arg-type]
                relay=str(ts_data.get("relay", "")),
                peers=ts_data.get("peers", ()),  # type: ignore[arg-type]
                server_listening=listening,
                server_bind_addresses=bind_addrs,
                server_port=MINECRAFT_PORT,
                remote_tailscale_reachable=remote_reachable,
                reachability_summary=reachability_summary,
                error=" · ".join(e for e in errors if e),
            )
            self.network_received.emit(network_status)

        def on_ver(res: CommandResult) -> None:
            pending["version"] = res
            maybe_finish()

        def on_status(res: CommandResult) -> None:
            pending["status"] = res
            maybe_finish()

        def on_ss(res: CommandResult) -> None:
            pending["ss"] = res
            maybe_finish()

        self._runner.run("tailscale", ["version"], on_ver)
        self._runner.run("tailscale", ["status", "--json"], on_status)
        self._runner.run(
            "ss", ["-H", "-ltn", f"sport = :{MINECRAFT_PORT}"], on_ss
        )
        return True

    def cleanup(self) -> None:
        self._runner.terminate_all()
