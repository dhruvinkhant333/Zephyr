from zephyr.core.network import (
    assess_remote_reachability,
    parse_firewalld_zones,
    parse_ss_listening,
    parse_tailscale_serve_json,
    parse_tailscale_status_json,
    parse_tailscale_version,
)


def test_parse_tailscale_version():
    raw = "1.106.4\n  tailscale commit: abcdef\n"
    assert parse_tailscale_version(raw) == "1.106.4"
    assert parse_tailscale_version("") == "unavailable"


def test_parse_tailscale_status_json_strips_secrets():
    raw = """
    {
      "BackendState": "Running",
      "TUN": true,
      "AuthURL": "https://secret.example/auth-token",
      "TailscaleIPs": ["100.64.0.10", "fd00::10"],
      "Self": {
        "PublicKey": "nodekey:secret",
        "HostName": "mc-host",
        "DNSName": "mc-host.example.ts.net.",
        "OS": "linux",
        "Online": true,
        "Relay": "hkg",
        "Addrs": ["203.0.113.5:41641"]
      },
      "Peer": {
        "nodekey:peer1": {
          "PublicKey": "nodekey:peer1",
          "HostName": "laptop",
          "DNSName": "laptop.example.ts.net.",
          "OS": "linux",
          "TailscaleIPs": ["100.64.0.11"],
          "Online": true,
          "Addrs": ["198.51.100.2:41641"]
        }
      }
    }
    """
    parsed = parse_tailscale_status_json(raw)
    assert parsed["backend_state"] == "Running"
    assert parsed["tun_active"] is True
    assert parsed["self_hostname"] == "mc-host"
    assert parsed["self_dns_name"] == "mc-host.example.ts.net"
    assert parsed["tailscale_ips"] == ("100.64.0.10", "fd00::10")
    assert parsed["online"] is True
    assert parsed["relay"] == "hkg"

    # Verify secrets/WAN addresses are never retained in parsed output
    serialized = repr(parsed)
    assert "nodekey:" not in serialized
    assert "auth-token" not in serialized
    assert "203.0.113.5" not in serialized
    assert "198.51.100.2" not in serialized

    peers = parsed["peers"]
    assert len(peers) == 1
    assert peers[0].hostname == "laptop"
    assert peers[0].online is True


def test_parse_tailscale_status_json_invalid():
    assert parse_tailscale_status_json("") == {}
    assert parse_tailscale_status_json("{invalid") == {}


def test_parse_ss_listening():
    raw = (
        "LISTEN 0 4096 [::ffff:127.0.0.1]:25565 *:*\n"
        "LISTEN 0 4096 127.0.0.1:25565 *:*\n"
    )
    listening, addrs = parse_ss_listening(raw)
    assert listening is True
    assert addrs == ("127.0.0.1:25565",)

    listening_empty, addrs_empty = parse_ss_listening("")
    assert listening_empty is False
    assert addrs_empty == ()


def test_assess_remote_reachability_distinguishes_loopback_from_tailnet():
    reachable, summary = assess_remote_reachability(
        listening=True,
        bind_addresses=("127.0.0.1:25565",),
        tailscale_running=True,
        tailscale_ips=("100.64.0.10",),
    )
    assert reachable is False
    assert "loopback" in summary.lower()
    assert "127.0.0.1" in summary

    reachable_all, summary_all = assess_remote_reachability(
        listening=True,
        bind_addresses=("0.0.0.0:25565",),
        tailscale_running=True,
        tailscale_ips=("100.64.0.10",),
    )
    assert reachable_all is True
    assert "non-loopback" in summary_all.lower()

    reachable_off, _ = assess_remote_reachability(
        listening=False,
        bind_addresses=(),
        tailscale_running=True,
    )
    assert reachable_off is False


def test_parse_tailscale_serve_and_firewalld_zones():
    assert parse_tailscale_serve_json("{}") == (False, "Not configured")
    assert parse_tailscale_serve_json("") == (False, "Not configured")
    active, desc = parse_tailscale_serve_json('{"TCP": {"25565": {}}}')
    assert active is True
    assert "25565" in desc

    state, zones = parse_firewalld_zones(
        "FedoraWorkstation\n  interfaces: eth0\n"
    )
    assert state == "running"
    assert "FedoraWorkstation (eth0)" in zones


def test_privacy_mode_skips_tailscale_cli_and_hides_tailnet_ips(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from zephyr.core.network import NetworkService
    from zephyr.core.process import CommandResult
    from zephyr.core.settings import SettingsManager
    from zephyr.models.diagnostics import NetworkStatus, TailscalePeer
    from zephyr.ui.main_window import MainWindow

    _app = QApplication.instance() or QApplication([])
    svc = NetworkService(minecraft_port=25565, privacy_mode=True)
    calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_run(program, args, callback, timeout_ms=15000):
        calls.append((program, tuple(args)))
        callback(
            CommandResult(
                program=program,
                args=tuple(args),
                exit_code=0,
                exit_status=None,
                stdout="LISTEN 0 4096 127.0.0.1:25565 0.0.0.0:*\n",
                stderr="",
            )
        )
        return True

    monkeypatch.setattr(svc._runner, "run", fake_run)
    emitted: list[NetworkStatus] = []
    svc.network_received.connect(emitted.append)

    assert svc.refresh() is True
    assert [c[0] for c in calls] == ["ss"]
    assert all(c[0] != "tailscale" for c in calls)
    assert len(emitted) == 1
    assert emitted[0].privacy_mode is True
    assert emitted[0].tailscale_ips == ()
    assert emitted[0].peers == ()

    # Verify UI hides any Tailnet IPs / hostnames and disables tunnel button in Privacy Mode
    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
    )
    try:
        window.settings_page.privacy_mode_check.setChecked(True)
        assert window.network_service.privacy_mode is True

        # Even if a NetworkStatus carried stale Tailnet fields, UI refuses to display them
        leaky_status = NetworkStatus(
            tailscale_installed=True,
            tailscale_running=True,
            backend_state="Running",
            self_hostname="secret-host",
            self_dns_name="secret.ts.net",
            tailscale_ips=("100.64.0.99",),
            peers=(TailscalePeer("peer-one", "peer.ts.net", "linux", ("100.64.0.2",), True),),
            server_listening=True,
            server_bind_addresses=("127.0.0.1:25565",),
            privacy_mode=True,
        )
        window.update_network(leaky_status)
        assert window.overview_page.network_kv._values["tailscale"].text() == "Disabled (Privacy Mode)"
        assert window.overview_page.network_kv._values["ts_ip"].text() == "Hidden (Privacy Mode)"
        assert "100.64.0.99" not in window.overview_page.network_kv._values["ts_ip"].text()
        assert window.network_page.ts_badge.text() == "Disabled (Privacy Mode)"
        assert "100.64.0.99" not in window.network_page.ts_kv._values["ips"].text()
        assert "secret-host" not in window.network_page.ts_kv._values["hostname"].text()
        assert window.network_page.peers_table.rowCount() == 0

        dlg = window.overview_page.build_invite_dialog()
        try:
            assert dlg.privacy_mode_banner.isHidden() is False
            assert dlg.start_tunnel_button.isEnabled() is False
        finally:
            dlg.close()

        # Plain-language Tailscale read-only note exists on NetworkPage
        assert "never starts, stops, or modifies tailscale" in window.network_page.privacy_note_banner.label.text().lower()
    finally:
        window.close()
