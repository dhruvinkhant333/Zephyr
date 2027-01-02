# Zephyr

**Local-first Minecraft Host+Play Hub for Linux (Fedora / KDE Plasma)** — built with Python, PySide6 (Qt 6), zero ads, zero cloud lock-in, and zero third-party runtime pip dependencies beyond PySide6.

> **Version:** `v1.3.0` (prepared on `dev`; pending owner review, tag, and publication).
> **License:** MIT ([`LICENSE`](LICENSE), Copyright (c) 2026 Zephyr).
> **Repository:** https://github.com/dhruvinkhant333/Zephyr

---

## Why Zephyr?

Hosting Minecraft for friends on the same Linux laptop you play on shouldn't require juggling terminals, guesswork JVM flags, or bloated cloud launchers.

- **Simple Mode (Default):** A calm, gamer-friendly 5-tab layout (`Overview`, `Players`, `Backups`, `Settings`, `User Guide`) with plain-language controls, readiness badges, one-click friend invites, and safe presets.
- **Advanced Mode (1-Click Toggle):** Reveals all 11 tabs (adding `Server`, `Performance`, `Live Console`, `Restore`, `Storage`, and `Network` with deep diagnostics and raw config keys) without losing anything.
- **Local-First Security:** Servers bind to `127.0.0.1` by default, zero `shell=True` or `sudo`, and authentication secrets (`offline-utils-auth.json`, `playit.toml`) are never read or logged.

---

## Key Features (`v1.3.0`)

- **Custom Backup Controls & Guarded Delete:** Choose **Full Server** or **World Only** scope, custom exclude patterns, fast **Reflink** directory copies or compressed **`.tar.gz`** archives, retention count, and optional **GiB storage cap** with oldest-first auto-pruning right inside the **Backups** tab — plus a confirmation- and containment-guarded **Delete Selected...** button.
- **Strict Privacy Mode (Zero Tailscale Probing):** Toggle **Strict Privacy Mode** directly on the **Network** tab to stop all `tailscale` CLI checks, hide Tailnet IPs and device names, and disable external sharing tunnels.
- **Progressive-Disclosure UX & Quick Friend Sharing:** Calm **Simple Mode** with collapsible technical drawers (`CollapsibleSection`), contextual controls inside **Backups** and **Network**, **Quick Links** in **Settings**, **`playit.gg` (`Recommended · 1-Click · Auto-Off`)** at the top of **Invite Friends**, and 1-click **Copy Turn ON / Turn OFF Command** helpers for on-demand Tailscale (never runs `sudo`).

- **Built-in Beginner User Guide:** Read-only, plain-language **User Guide** tab visible in both Simple Mode and Advanced Mode covering Quick Start, Daily Play Flow, Playing with Friends, Backups & Safe Restore, tab explanations, and Quick Troubleshooting.

- **Pure Zephyr Engineering Identity:** Package renamed to `zephyr`, CLI entrypoint to `zephyr`, desktop/AppStream App-ID to `io.github.dhruvinkhant333.Zephyr`, generic default systemd unit names (`minecraft-server.service`, `minecraft-backup.service`, `minecraft-backup.timer`), and automatic non-destructive migration from `~/.config/leoworld-control-center` to `~/.config/zephyr`.

- **Non-Destructive Safe 1-Click World Restore:** Hard preflight checks (stopped server, free port, symlink/containment guards, MC 26.x + classic snapshot verification, disk headroom), atomic `.pre-restore-<timestamp>` safety copy before copying with allowlisted `cp -a --reflink=auto -T --`, automatic rollback on failure, and dual-mode UI (Simple Mode **Restore Selected...** and Advanced Mode **Run Safe Restore...** alongside manual CLI recovery steps).
- **Read-Only Crash Explainer & Allowlisted Live Quick Actions:** Bounded (`256 KiB`), symlink-safe, redacted diagnosis of `logs/latest.log` and the newest `crash-reports/*.txt` for Java mismatch, port-in-use, OOM, EULA, mod/plugin dependency, and world lock/corruption errors, plus parameterless allowlisted live stdin actions (`save-all`, `whitelist reload`, `list`) for running managed servers.
- **Lightweight Idle Auto-Wake Proxy (`lazymc` Pattern):** Opt-in localhost-only (`127.0.0.1`) sleeping-server responder (`whitelist_only` default, cooldown `10..300 s`, bounded buffers/connections/idle timeout) that shows a sleeping MOTD and immediately releases the port before waking the server when an allowed friend joins.

- **Create or Import Any Local Server:** 1-screen **Create New Server** wizard supporting **Paper** (Fill v3 API), **Fabric** (Meta v2 API), and **Vanilla** (Mojang Piston Meta v2, SHA-1 verified), plus an **Import Existing Server** wizard that detects loader, port, world layout, and JARs safely.
- **Optional Auto-Adoptium Java Runtime:** Automatically detects local Java runtimes, maps Minecraft version → required Java major (`26.1+ → 25`, `1.20.5–1.21.x → 21`, `1.18–1.20.4 → 17`, `1.17 → 16`, `≤1.16.5 → 8`), and optionally downloads a SHA-256 verified **Adoptium Temurin Linux JRE** (`~/.local/share/zephyr/runtimes/`).
- **Direct Managed Java Runner & Host+Play JVM Tuning:** Launches standalone servers directly via `QProcess` (no systemd setup required) with optional unprivileged `nice` priority, **`host_play_zgc`** (generational ZGC + `SoftMaxHeapSize` on Java 21+), **`aikar_g1gc`**, and **`minimal`** presets, live redacted stdout/stderr console, and live `whitelist reload`.
- **Host Free RAM Guard & Session Automation:** Reads `/proc/meminfo` and warns before starting when free RAM is low for hosting + playing together; includes **Keep-Awake** (`systemd-inhibit`), **Auto-Stop on Empty** (SLP-verified countdown), and **Backup on Stop** (both `systemd_user` and `managed_process`).
- **Curated 1-Click Modrinth Essentials:** SHA-512 verified install and safe confined removal for 6 curated add-ons: `lithium`, `ferrite-core`, `geyser`, `floodgate`, `easyauth`, and `skinsrestorer` (automatically maps Fabric → `mods/`, Paper → `plugins/`, and marks Vanilla honestly incompatible).
- **Safe Friend Sharing & Whitelist Safety Gate:** Built-in **Invite Friends** guide supporting **Tailscale Machine Share** (read-only Serve/Funnel posture inspection) and optional per-profile **`playitd --ipc stdio`** tunnels. Refuses to start a public `playit.gg` tunnel on an offline-mode server unless **Friends-Only Mode** (`white-list=true`) is enabled.
- **Safe Atomic Config & Whitelist Edits:** Diff preview, explicit confirmation, `.pre-change-<timestamp>` backup copy, `O_NOFOLLOW` symlink checks, and atomic `os.replace()` for narrow `server.properties` tuning (including `enforce-secure-profile`) and exact-case `whitelist.json` Add/Remove — never touching `server-ip` or auth secret files.
- **Backups, Verification & Observability:** Standalone non-destructive reflink backups (`cp -a --reflink=auto -T` + **Back Up Now**), `systemd_user` backup unit integration, Minecraft 26.x + classic snapshot verification, restore preflight CLI guide, multi-core-normalized performance sparklines with 30s startup grace and overload alerts, and deduplicated desktop notifications.

---

## Requirements & Setup (Fedora Linux)

- **Platform:** Linux with **PySide6 >= 6.6** (tested on Fedora Linux / KDE Plasma Wayland).
- **Python:** `>= 3.12` (verified on Python `3.15.3`).
- **Optional System Tools:** `systemd --user` / `journalctl` (for systemd-managed profiles), `tailscale`, `playit` / `playitd` (for built-in tunnels), `firewall-cmd`, `btrfs-progs`, `ss`, `ps`, `df`, `du`, `findmnt`. Missing optional tools degrade gracefully.

### Download AppImage (Recommended for Linux)

Download `Zephyr-1.3.0-x86_64.AppImage` (and optional `SHA256SUMS.txt`) from the [GitHub Releases](https://github.com/dhruvinkhant333/Zephyr/releases) page, then run:

```bash
chmod +x Zephyr-1.3.0-x86_64.AppImage
./Zephyr-1.3.0-x86_64.AppImage
```

### Install & Run From Source

Reuse Fedora's system Qt 6 / PySide6 packages inside a local virtualenv:

```bash
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install --no-build-isolation --no-deps -e .
```

> **Fedora tip:** If `pip` complains about missing `setuptools` or conflicts with system `pytest`, install `python3-setuptools` via `dnf` or run `pip install --ignore-installed pytest` inside the venv.

Launch Zephyr:

```bash
.venv/bin/zephyr
# or directly from source:
PYTHONPATH=src .venv/bin/python -m zephyr
```

Optional user-level desktop launcher, SVG icon, and AppStream metadata (`~/.local/share`):

```bash
./scripts/install-desktop.sh
# Remove with:
./scripts/uninstall-desktop.sh
```

### Keyboard Shortcuts

- `Alt+1`–`Alt+9`, `Alt+0`: Jump between pages (`Overview`, `Server`, `Performance`, `Live Console`, `Players`, `Backups`, `Restore`, `Storage`, `Network`, `Settings`).
- `Ctrl+R` / `F5`: Refresh active diagnostics.

### Running Tests & Static Checks

All automated tests run 100% offline using `tmp_path` fixtures, mocks, and synthetic dummy scripts (never touching real systemd units, worlds, Tailscale, firewalld, or live APIs):

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v
.venv/bin/python -m compileall -q src tests
git diff --check
```

---

## Security & Privacy Guarantees

- **No `shell=True`, no `sudo`, no privilege escalation:** External commands run exclusively through [`AsyncCommandRunner`](src/zephyr/core/process.py) against a frozen executable allowlist (`systemctl`, `journalctl`, `du`, `df`, `findmnt`, `btrfs`, `tailscale`, `ss`, `ps`, `firewall-cmd`, `cp`).
- **Secret Isolation:** `offline-utils-auth.json`, related mod credential files, and `playit.toml` are never opened, read, logged, or displayed; stdout/stderr, logs, and notifications pass through `redact_sensitive_text()`.
- **HTTPS + Hash Verification:** Server JARs, Adoptium JREs, and curated Modrinth add-ons enforce HTTPS-only URLs, temp-file staging, and SHA-512 / SHA-256 (or labeled Mojang SHA-1) verification before `os.replace()`. JRE extraction uses `tarfile.extractall(..., filter="data")` with tar-slip/symlink checks.
- **Explicit Consent Gates:** Never writes `eula=true` without an unchecked user checkbox, never auto-binds `server-ip` to `0.0.0.0`, and never exposes an un-whitelisted offline-mode server to `playit.gg`.

See [`docs/SAFETY.md`](docs/SAFETY.md), [`SECURITY.md`](SECURITY.md), and [`docs/architecture/SECURITY_MODEL.md`](docs/architecture/SECURITY_MODEL.md).

---

## Known Limitations & Compatibility

- **Linux & PySide6 Required:** Windows and macOS are **not** supported or tested.
- **Engine Scope:** **Paper**, **Fabric**, and **Vanilla** Java Edition servers are supported in `v1.3.0` (both `managed_process` and `systemd_user` profiles). **Forge**, **NeoForge**, **Purpur**, **Velocity**, and **Bedrock Dedicated Server** remain **Planned** (see [`docs/FUTURE_ROADMAP.md`](docs/FUTURE_ROADMAP.md)).
- **Live `playitd` IPC Variance:** `parse_playit_ipc_line()` defensively parses common JSON event shapes and was verified offline against a synthetic mock agent; real-world `playitd` IPC output formats may vary by agent release.
- **Safe Non-Destructive World Restore:** Safe 1-click restore is implemented while preserving the previous directory at `.pre-restore-<timestamp>` and automatically rolling back on copy failure; manual CLI recovery steps remain available in Advanced Mode.
- **Offline-Mode Identity:** When `online-mode=false`, usernames are unauthenticated at the Minecraft protocol layer and differing casing yields distinct offline UUIDv3 entries.

---

## Documentation Map

- Product & Roadmap: [`docs/PRODUCT_CHARTER.md`](docs/PRODUCT_CHARTER.md) · [`docs/PRODUCT_ROADMAP.md`](docs/PRODUCT_ROADMAP.md) · [`docs/FUTURE_ROADMAP.md`](docs/FUTURE_ROADMAP.md) · [`docs/compatibility/SERVER_COMPATIBILITY_MATRIX.md`](docs/compatibility/SERVER_COMPATIBILITY_MATRIX.md)
- Architecture & Safety: [`docs/architecture/SYSTEM_ARCHITECTURE.md`](docs/architecture/SYSTEM_ARCHITECTURE.md) · [`docs/architecture/SECURITY_MODEL.md`](docs/architecture/SECURITY_MODEL.md) · [`docs/REMOTE_ACCESS_ARCHITECTURE.md`](docs/REMOTE_ACCESS_ARCHITECTURE.md)
- Development: [`docs/development/PROJECT_HANDOFF.md`](docs/development/PROJECT_HANDOFF.md) · [`docs/development/PYTHON_SKILL_MATRIX.md`](docs/development/PYTHON_SKILL_MATRIX.md) · [`CHANGELOG.md`](CHANGELOG.md)
