# LeoWorld Control Center

Native Fedora KDE desktop management application for the existing LeoWorld
Minecraft server (`leoworld-26.4.service`).

## Implemented Features (`v0.2.0`)

- **Native Fedora KDE Integration**: Bundled SVG icon, `org.leoworld.ControlCenter` Wayland/KDE desktop file ID, single-instance window activation (`SingleInstanceGuard`), AppStream metainfo, and user-level `~/.local/share` install/uninstall scripts.
- **Overview**: Real-time dashboard summarizing server state, uptime, memory, CPU/threads, localhost SLP player count, backup timer/service/snapshots, storage usage, Tailscale & port `25565` status, and host environment details.
- **Server**: Detailed `systemd --user` telemetry (`LoadState`, `ActiveState`, `SubState`, `UnitFileState`, `MainPID`, cgroup memory/CPU, restarts), verified Java process health (`ps`), read-only localhost Server List Ping (SLP) player count, `online-mode=false` security warning, and guarded Start / Graceful Stop / Restart controls.
- **Live Console**: Read-only systemd journal viewer (`journalctl --user -u leoworld-26.4.service`) with history loading, live follow mode, pause/resume, visible-buffer filtering, scroll-to-latest, and local view clear.
- **Backups**: Read-only inspection of `leoworld-backup.timer`, `leoworld-backup.service`, health & retention diagnostics, storage trends, journal run history, disk space, and snapshot inventory in `~/Minecraft-Server-Backups`.
- **Restore**: Read-only backup inventory preview communicating that restore execution is disabled in `v0.2.0`.
- **Storage**: Read-only `/home` filesystem capacity, mount options (`compress=zstd:1`), Btrfs allocation metrics, and backup footprint.
- **Network**: Read-only Tailscale diagnostics (version, state, Serve status, device, private tailnet peers), `firewalld` active zone summary, local port `25565` listener verification, and explicit distinction between local loopback listening (`127.0.0.1:25565`) and remote Tailscale reachability.
- **Settings**: Atomic local JSON preferences under `$XDG_CONFIG_HOME/leoworld-control-center/settings.json` for dark theme (`Obsidian Dark`, `Slate Dark`), refresh interval, and Live Console display options.
- **Keyboard Shortcuts**: `Alt+1`..`Alt+8` switch navigation pages; `Ctrl+R` or `F5` refreshes diagnostics.

## Installation

On Fedora Linux (reusing the system-installed `PySide6` Qt 6 package):

```bash
cd ~/Projects/LeoWorld-Control-Center
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install --no-build-isolation --no-deps -e .
```

For development and running tests:

```bash
pip install --no-build-isolation -e ".[dev]"
```

### User-Level KDE Desktop Integration (`~/.local/share`)

Install the desktop launcher, SVG icon, and AppStream metadata for the current user (will not overwrite existing files unless `--force` is passed):

```bash
./scripts/install-desktop.sh
```

Uninstall user-level desktop integration:

```bash
./scripts/uninstall-desktop.sh
```

## Launch

```bash
cd ~/Projects/LeoWorld-Control-Center
source .venv/bin/activate
PYTHONPATH=src python -m leoworld_control_center
```

Or run the installed entry point from any directory:

```bash
/home/Leo/Projects/LeoWorld-Control-Center/.venv/bin/leoworld-cc
```

Run the test suite:

```bash
.venv/bin/pytest -v
```

## Architecture

The codebase follows a local-first, modular separation under `src/leoworld_control_center/`:

- `models/`: Immutable dataclasses for server status, process health, operation outcomes, backup inventory/health/runs, storage/network diagnostics, and validated settings.
- `core/`: Asynchronous `QProcess` services with an explicit executable allowlist (`systemctl`, `journalctl`, `du`, `df`, `findmnt`, `btrfs`, `tailscale`, `ss`, `ps`, `firewall-cmd`), non-blocking localhost SLP status ping (`QTcpSocket`), read-only `server.properties` inspection, and atomic XDG settings persistence.
- `ui/`: PySide6 `MainWindow`, `SidebarNav` + `QStackedWidget` navigation, reusable cards/badges/banners, dark themes (`Obsidian Dark`, `Slate Dark`), and 8 scrollable pages (`Overview`, `Server`, `Live Console`, `Backups`, `Restore`, `Storage`, `Network`, `Settings`).
- `packaging/` & `scripts/`: Freedesktop `.desktop`, AppStream `.metainfo.xml`, and safe user-level install/uninstall scripts.
- `docs/`: [`SAFETY.md`](docs/SAFETY.md) and [`REMOTE_ACCESS_ARCHITECTURE.md`](docs/REMOTE_ACCESS_ARCHITECTURE.md).

## Safety

- Uses the existing `systemd --user` units (`leoworld-26.4.service`, `leoworld-backup.timer`, `leoworld-backup.service`).
- Never runs `shell=True`, never invokes `sudo`, and never launches a second Minecraft server.
- Never modifies world data, server configuration, Btrfs layout, backup retention, firewall rules, or Tailscale exposure.
- Never reads, stores, or logs authentication secrets (`offline-utils-auth.json`, Tailscale keys, or WAN endpoints).
- Requires confirmation before every server Start, Stop, or Restart operation and verifies the resulting `systemd` state.

## Troubleshooting

- **PySide6 import error in `.venv`**: Ensure the virtual environment was created with `--system-site-packages` and Fedora's `python3-pyside6` package is installed (`python3 -c "import PySide6"`).
- **KDE task manager icon missing**: Ensure `desktopFileName` matches `org.leoworld.ControlCenter` (configured automatically in `app.py`) and run `./scripts/install-desktop.sh`.
- **Remote Tailscale clients cannot reach port `25565`**: By default, `server-ip=127.0.0.1` binds Minecraft exclusively to localhost. See [`docs/REMOTE_ACCESS_ARCHITECTURE.md`](docs/REMOTE_ACCESS_ARCHITECTURE.md) for the researched private remote-access design.
- **`online-mode=false` security banner**: Indicates Mojang/Microsoft player authentication is disabled in `server.properties`. Tailscale encrypts network transport between tailnet devices, which is separate from Minecraft username verification.
- **Player count shows `Unavailable`**: Player count uses read-only localhost Server List Ping (`127.0.0.1:25565`) when the server is active and `enable-status=true`; it reports `Unavailable` when stopped or disabled.
- **Unprivileged Btrfs chunk details**: `btrfs filesystem usage -b` runs without `sudo`; overall Btrfs capacity and allocation metrics are shown, while kernel per-device chunk details require root and are safely omitted.
