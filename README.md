# Zephyr

Local-first Minecraft **Host+Play Hub** desktop application for Fedora Linux / KDE Plasma, built with Python, PySide6 (Qt 6), and systemd user services.

> **Current Status:** `v0.2.0` is the latest committed release tag. Branch `feat/v0.4-universal-zephyr` implements the **Zephyr** rebrand, the **Host+Play Session Hub** (`feat/host-play-hub`), **Universal `ServerProfile` registry**, **`ManagedServerRunner`** (auto-Java + ZGC/Aikar presets + live redacted console), **Create New Server wizard** (Paper Fill v3 / Fabric Meta v2 / Vanilla Piston Meta v2 + optional Adoptium JRE), **curated Modrinth 1-click essentials**, built-in **`playitd --ipc stdio` tunnel controller** (with offline-mode whitelist safety gate), and **standalone non-destructive reflink backups** (`245` headless pytest tests passing offline; pending owner review, tag, and publication). Legacy `systemd --user` unit defaults (`leoworld-26.4.service` / `leoworld-backup.service`) remain intact as the auto-seeded default profile.
> **License:** MIT ([`LICENSE`](LICENSE), Copyright (c) 2026 LeoWorld).

## What It Does

Zephyr monitors and safely manages an existing `systemd --user` Minecraft server without duplicating process managers, modifying backup retention scripts, binding servers to public interfaces, or exposing authentication secrets.

- **Server Lifecycle (`v0.1.0+`)**: Read-only telemetry via `systemctl --user`, Java process verification (`ps`), and explicitly confirmed Start / Graceful Stop / Restart controls with post-action state verification.
- **Live Console (`v0.1.0+`)**: Read-only `journalctl` viewer with history buffering, live follow mode, pause/resume, visible-line search, and safe subprocess cleanup on exit.
- **Storage & Backup Diagnostics (`v0.1.0+`)**: Read-only disk capacity (`df`), mount options (`findmnt`), unprivileged Btrfs metrics (`btrfs filesystem usage -b`), and backup timer/service/journal inspection.
- **Remote Access Diagnostics (`v0.3.0` prepared)**: Read-only assessment of local port listeners (`ss`), Tailscale daemon & peers (`tailscale status --json`), Tailscale Serve TCP forwarding (`tailscale serve status --json`), Funnel public-exposure detection, and `firewalld` zones.
- **Player & Offline Identity Visibility (`v0.3.0` prepared)**: Read-only localhost SLP sampling, bounded non-chat journal session parsing, `whitelist.json` / `ops.json` / `usercache.json` inspection, and offline-mode UUIDv3 case-sensitivity diagnostics — strictly excluding authentication mod secret files.
- **Performance History & Overload Alerts (`v0.3.0` prepared)**: Monotonic-interval CPU calculation, cgroup memory tracking, bounded local trend history, Qt sparkline charts, sustained hysteresis overload detection, and recovery tracking.
- **Backup Verification & Restore Preflight (`v0.3.0` prepared)**: Non-destructive snapshot structural verification (metadata-only `stat`/`lstat` on auth config, symlink escape protection, `.mca` checks) and read-only restore readiness checklist with copyable CLI recovery steps.
- **Host+Play Session Hub (`feat/host-play-hub`)**: Calm **Simple Mode** default (4 focused tabs: Overview, Players, Backups, Settings) with an **Advanced Mode** toggle revealing all 10 diagnostic tabs unchanged; server readiness classification (`Stopped`, `Loading World...`, `Ready for Players`, `Stopping...`, `Failed`, `Unknown`), host RAM headroom warning before Start, **Copy Join Address** (`Private Tailnet` vs `Local-Only`), cross-platform **Invite Friends** dialog with read-only GeyserMC crossplay detection, hardware presets (`Host+Play Laptop (5-8 Players)` / `Dedicated / High-Spec`), **Keep-Awake** (`systemd-inhibit`), **Auto-Stop on Empty** (SLP-verified), and **Backup on Stop** (`leoworld-backup.service`).
- **Safe Atomic Config & Whitelist Controls (`feat/host-play-hub`)**: Diff preview, explicit confirmation, `.pre-change-<timestamp>` backup copy, `O_NOFOLLOW` symlink guards, atomic `os.replace()` + post-write verification for narrow `server.properties` tuning keys and exact-case `whitelist.json` Add/Remove (never touching `server-ip` or `offline-utils-auth.json`).
- **Notifications & Desktop Polish (`v0.3.0` prepared)**: Deduplicated cooldown-gated desktop alerts, optional system tray fallback, secret redaction in alert text, and off-thread snapshot verification.
- **Universal Profiles, Direct Runner & Provisioning (`v0.4.0`, `feat/v0.4-universal-zephyr`)**: Atomic `profiles.json` registry + Import Server wizard, `enforce-secure-profile` safe toggle, `ManagedServerRunner` with Java version detection and `host_play_zgc` / `aikar_g1gc` / `minimal` JVM presets, live redacted console output + live `whitelist reload`, 1-screen Create New Server wizard (Paper Fill v3 / Fabric Meta v2 / Vanilla + optional hash-verified Adoptium Temurin JRE), and 6 curated Modrinth essentials (`lithium`, `ferrite-core`, `geyser`, `floodgate`, `easyauth`, `skinsrestorer`) with SHA-512 verification.
- **Built-in `playit.gg` Tunnel & Standalone Backups (`v0.4.0`, `feat/v0.4-universal-zephyr`)**: Optional per-profile `playitd --ipc stdio` controller (never reads `playit.toml`; enforces whitelist safety gate on offline-mode servers) wired into `InviteFriendsDialog` and `OverviewPage`, plus non-destructive `cp -a --reflink=auto -T` standalone backups and **Back Up Now** for `managed_process` profiles alongside unchanged `leoworld-backup.service` support for `systemd_user`.

## Supported Platform & Requirements

- **Tested Platform:** Fedora Linux / KDE Plasma (Wayland desktop integration via `org.leoworld.ControlCenter`).
- **Python:** `>= 3.12` (verified locally on Python `3.15.2` with PySide6 / Qt 6). Windows and macOS are **not** currently supported or tested (`systemd --user`, `journalctl`, `ss`, `firewall-cmd`, and Btrfs tooling assume Linux).
- **Fedora Prerequisites:**
  - `python3 >= 3.12` and `systemd` user session (`systemd --user`, `systemctl`, `journalctl`).
  - `python3-pyside6` (`PySide6 >= 6.6` — recommended via Fedora system packages with `--system-site-packages`).
  - `desktop-file-utils` (optional, for validating `.desktop` installation via `desktop-file-validate` / `update-desktop-database`).
- **Optional Runtime Integrations:**
  - `tailscale` (Tailscale CLI/daemon for tailnet status, peers, and `tailscale serve status --json` checks).
  - `firewalld` (`firewall-cmd` for read-only active zone and port exposure checks).
  - `btrfs-progs` (`btrfs filesystem usage -b` for Btrfs capacity metrics).
  - Standard Linux utilities: `iproute` (`ss`), `procps-ng` (`ps`), `coreutils` (`df`, `du`), and `util-linux` (`findmnt`). Missing optional tools degrade gracefully to unavailable/unknown status states.
- **Compatibility Honesty:** Both `systemd --user` profiles (preserving `leoworld-26.4.service` / `leoworld-backup.service` defaults) and standalone `managed_process` profiles (Paper / Fabric / Vanilla Java servers) are supported on Linux. Windows, macOS, Forge/NeoForge installers, and Bedrock Dedicated Server runners are **not** currently implemented or tested.

## Installation & Development Setup

Public repository clone instructions are pending publication (no public remote is configured yet). From a local checkout on Fedora Linux (reusing Fedora's system Qt 6 / PySide6 installation):

```bash
cd /path/to/LeoWorld-Control-Center
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install --no-build-isolation --no-deps -e .
```

For development and running tests:

```bash
pip install --no-build-isolation --no-deps -e .
pip install pytest
```

### Keyboard Shortcuts

- `Alt+1`–`Alt+9`, `Alt+0`: Switch across the 10 sidebar pages (`Overview`, `Server`, `Performance`, `Live Console`, `Players`, `Backups`, `Restore`, `Storage`, `Network`, `Settings`).
- `Ctrl+R` / `F5`: Trigger an immediate refresh across diagnostics services.

### Launching & User-Level Desktop Integration

Run from source:

```bash
PYTHONPATH=src .venv/bin/python -m leoworld_control_center
# or, after editable install:
.venv/bin/leoworld-cc
```

Install launcher, SVG icon, and AppStream metadata into `~/.local/share`:

```bash
./scripts/install-desktop.sh
# To remove:
./scripts/uninstall-desktop.sh
```

### Running Tests & Static Checks

All tests run headless using mocks and temporary directories (they never control real systemd units, Tailscale, firewalld, or live worlds):

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v
.venv/bin/python -m compileall -q src tests
git diff --check
```

## Security & Privacy Principles

- **No `shell=True`, no `sudo`, no privilege escalation.** External commands execute exclusively through [`AsyncCommandRunner`](src/leoworld_control_center/core/process.py) against a frozen executable allowlist.
- **Strict Secret Isolation:** Authentication files (including `offline-utils-auth.json`) are never opened, read, logged, or surfaced; alert messages apply redaction patterns before recording.
- **Localhost-By-Default:** Keep Minecraft bound to `127.0.0.1` (`server-ip=127.0.0.1`); never enable Tailscale Funnel automatically; keep game transport separate from host administration.
- **Read-Only Default:** Monitoring never mutates world saves, backup retention, `server.properties`, or player whitelists.

See [`docs/SAFETY.md`](docs/SAFETY.md), [`SECURITY.md`](SECURITY.md), and [`docs/architecture/SECURITY_MODEL.md`](docs/architecture/SECURITY_MODEL.md).

## Roadmap

- **v0.3** *(in review)* — Security diagnostics, observability/performance history, read-only players, backup verification, and notifications.
- **v0.4** *(planned)* — Independent service controls and privacy profiles.
- **v0.5** *(planned)* — Universal server profiles and capability-driven adapter architecture.
- **v0.6** *(planned)* — Gameplay Studio and Hybrid Builder Mode.
- **v0.7** *(planned)* — Advanced server administration and native management integrations (e.g., localhost MSMP).
- **v0.8** *(planned)* — Multi-server operations.
- **v0.9** *(planned)* — Authorized private remote administration.
- **v1.0** *(planned)* — Stable universal platform, documented compatibility matrix, and packaging.

Details: [`docs/PRODUCT_CHARTER.md`](docs/PRODUCT_CHARTER.md) · [`docs/PRODUCT_ROADMAP.md`](docs/PRODUCT_ROADMAP.md) · [`docs/compatibility/SERVER_COMPATIBILITY_MATRIX.md`](docs/compatibility/SERVER_COMPATIBILITY_MATRIX.md)

## Known Limitations

- **Single-Server Coupling:** Default unit names (`leoworld-26.4.service`, `leoworld-backup.service`) and paths remain specialized until `v0.5` multi-profile adapters land.
- **Read-Only Restore & Config:** Restore execution and `whitelist.json` / `server.properties` writes are intentionally disabled; Restore provides a preflight checklist and copyable manual CLI commands.
- **Offline-Mode Identity:** With `online-mode=false`, usernames are unauthenticated at the Minecraft protocol layer; case variations produce distinct offline UUIDv3 identifiers.
- **Linux/systemd Required:** Non-Linux and non-systemd hosts are outside the current verified runtime matrix.

## Documentation Map

- Product: [`docs/PRODUCT_CHARTER.md`](docs/PRODUCT_CHARTER.md) · [`docs/PRODUCT_ROADMAP.md`](docs/PRODUCT_ROADMAP.md) · [`docs/PRODUCT_REQUIREMENTS.md`](docs/PRODUCT_REQUIREMENTS.md)
- Architecture: [`docs/architecture/SYSTEM_ARCHITECTURE.md`](docs/architecture/SYSTEM_ARCHITECTURE.md) · [`docs/architecture/SECURITY_MODEL.md`](docs/architecture/SECURITY_MODEL.md) · [`docs/REMOTE_ACCESS_ARCHITECTURE.md`](docs/REMOTE_ACCESS_ARCHITECTURE.md)
- Development & Portfolio: [`docs/development/PYTHON_SKILL_MATRIX.md`](docs/development/PYTHON_SKILL_MATRIX.md) · [`docs/development/ENGINEERING_JOURNAL.md`](docs/development/ENGINEERING_JOURNAL.md) · [`docs/development/PROJECT_HANDOFF.md`](docs/development/PROJECT_HANDOFF.md)
