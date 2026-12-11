from dataclasses import dataclass, field


@dataclass(frozen=True)
class StorageStatus:
    """Read-only filesystem, Btrfs, and backup storage diagnostics."""

    mount_point: str = ""
    source_device: str = ""
    filesystem_type: str = "unavailable"
    total_bytes: int | None = None
    used_bytes: int | None = None
    available_bytes: int | None = None
    usage_percent: float | None = None
    compression: str = "unavailable"
    subvolume: str = ""
    mount_options: str = ""
    btrfs_available: bool = False
    btrfs_device_size: int | None = None
    btrfs_allocated: int | None = None
    btrfs_unallocated: int | None = None
    btrfs_used: int | None = None
    btrfs_free_estimated: int | None = None
    btrfs_data_profile: str = ""
    btrfs_metadata_profile: str = ""
    backup_dir_path: str = ""
    backup_dir_bytes: int | None = None
    error: str = ""


@dataclass(frozen=True)
class TailscalePeer:
    """Safe, non-sensitive summary of a tailnet peer."""

    hostname: str
    dns_name: str
    os_name: str
    tailscale_ips: tuple[str, ...] = field(default_factory=tuple)
    online: bool = False


@dataclass(frozen=True)
class NetworkStatus:
    """Read-only Tailscale and local Minecraft listener diagnostics."""

    tailscale_installed: bool = False
    tailscale_running: bool = False
    tailscale_version: str = "unavailable"
    backend_state: str = "unknown"
    tun_active: bool = False
    self_hostname: str = ""
    self_dns_name: str = ""
    self_os: str = ""
    tailscale_ips: tuple[str, ...] = field(default_factory=tuple)
    online: bool | None = None
    relay: str = ""
    peers: tuple[TailscalePeer, ...] = field(default_factory=tuple)
    server_listening: bool | None = None
    server_bind_addresses: tuple[str, ...] = field(default_factory=tuple)
    server_port: int = 25565
    remote_tailscale_reachable: bool | None = None
    reachability_summary: str = ""
    tailscale_serve_configured: bool | None = None
    tailscale_serve_summary: str = "Not configured"
    firewall_state: str = "unavailable"
    firewall_zone_summary: str = ""
    error: str = ""
