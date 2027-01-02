# Changelog

All notable changes to **Zephyr** (formerly *LeoWorld Control Center*) are documented in this file.

> **Governance Note:** Released entries correspond to committed tags/baselines (`0.1.0`, `0.2.0`, `1.1.1`). `1.3.0` is prepared on branch `dev`, pending owner review, commit, tag, and GitHub release.

## [1.3.0] - 2027-01-02 (Prepared — `dev`)

### Added
- **Custom Backup Policies & Guarded Delete:** Added backward-compatible `AppSettings` options (`backup_scope`: `full_server` / `world_only`, `backup_exclude_patterns`, `backup_max_storage_gib`, `backup_compression`: `reflink` / `tar_gz`) with oldest-first auto-pruning by both retention count and GiB storage cap, `.tar.gz` verification/restore support, and a guarded **Delete Selected...** action confined strictly inside `backup_root`.
- **Strict Privacy Mode (Zero Tailscale Probing):** Added `privacy_mode_enabled` (default `False`) toggled directly on the **Network** tab. When enabled, `NetworkService` skips all `tailscale` CLI invocations, hides Tailnet IPs/devices/rows, and disables external sharing tunnels.
- **Progressive-Disclosure UX De-clutter & Contextual Controls:** Added reusable `CollapsibleSection` drawers across `Backups`, `Network`, `Players`, and `Server`, moved Backup Policy controls into `BackupsPage` (with live summary badge) and Strict Privacy Mode into `NetworkPage`, replaced duplicated `SettingsPage` controls with **Quick Links** (**Configure Backup Policy →**, **Privacy && Remote Access →**), and consolidated `PlayersPage` warnings into a single contextual banner.
- **`playit.gg` Recommended 1-Click Auto-Off & Tailscale Copy Helpers:** Promoted `playit.gg` to Option 1 in `InviteFriendsDialog` (`Recommended · 1-Click · Auto-Off`) with automatic tunnel shutdown when the server stops, and added **Copy Turn ON Command** / **Copy Turn OFF Command** clipboard buttons in both `InviteFriendsDialog` and `NetworkPage` (zero `sudo`/subprocess execution).
- **Saved Future Roadmap Notes:** Added [`docs/FUTURE_ROADMAP.md`](docs/FUTURE_ROADMAP.md) capturing the `v1.3.0` capability matrix, core strengths not to regress, and 8 planned future feature designs.

### Fixed
- **Standalone Backup Copy & Qt Label Polish:** Escaped literal `&` as `&&` in `CollapsibleSection` toggle buttons and `SettingsPage` Quick Links, updated the `InviteFriendsDialog` Privacy Mode notice to point to the **Network** tab, dynamically reflected `.tar.gz` vs. `cp -a --reflink=auto` and retention count on `BackupsPage` and `OverviewPage` (`AUTOMATED BACKUPS`), and hid empty journal history in Simple Mode when running in standalone mode.

## [1.2.0] - 2026-12-30 (Prepared — `dev`)

### Added
- **In-App Beginner-Friendly User Guide (`GuidePage`):** Added a clean, read-only, scrollable **User Guide** tab (`src/zephyr/ui/pages/guide_page.py`) visible in both **Simple Mode** and **Advanced Mode**, covering Quick Start, Daily Play Flow, Playing with Friends, Backups & Safe Restore, Simple vs. Advanced tabs, and Quick Troubleshooting in plain everyday English without breaking existing `Alt+1`–`Alt+0` shortcuts.

### Fixed
- **Managed Process Lifecycle & Status Sync:** Fixed the `TypeError` in `MainWindow._apply_server_status()` caused by `ManagedServerRunner.current_status()` passing `main_pid` as `int | None` instead of `str`, added defensive coercion in `ServerStatus` and UI display components (`StatusBadge`, `MetricTile`, `KeyValueGrid`), moved the `"Refreshing system information..."` status bar message before synchronous `emit_status()`, fixed the `Live Console` running/stopped badge and quick actions sync, blocked double-clicks during `activating`/`deactivating`/`reloading` transitions, and prevented `managed_process` profiles from querying systemd backup units.
- **`/proc/<pid>` Telemetry, Multi-Core CPU Normalization & 30s Startup Grace:** Added read-only `read_proc_metrics()` (`src/zephyr/core/server_diagnostics.py`) as a subprocess-free `/proc/<pid>` fallback and source for `cpu_usage_nsec`/`tasks_current` in `managed_process` mode, normalized multi-core CPU % against logical host CPU count (`os.cpu_count()`) for overload alerts and charts (showing unambiguous host % + raw % labels), added a 30-second startup warm-up grace window to prevent false-positive `CRITICAL` CPU alerts during JVM boot, scaled default memory thresholds (`1800 / 2200 MiB`) proportionally for `managed_process` profiles over 2 GiB, and cleaned up remaining stale systemd labels on `PerformancePage` and the `Live Console` sidebar tooltip.
- **PySide6 6.12 Teardown `SIGBUS` & Checkbox Checkmarks:** Blocked signals during forced `AsyncCommandRunner.terminate_all()` teardown to prevent `DeferredDelete` `SIGBUS` crashes on PySide6 6.12 / Qt 6.12, and added `src/zephyr/assets/check.svg` so checked checkboxes render crisp white checkmarks on dark themes.

## [1.1.1] - 2026-12-30 (Prepared — `fix/v1.1.1-backup-health`)

### Fixed
- **False-Positive `"Backup script missing"` for Standalone Profiles:** Updated `compute_backup_health(..., require_script=True)` and `BackupService.refresh_inventory()` (`src/zephyr/core/backup.py`) so `managed_process` profiles (or profiles with no configured external `backup_service`) skip external script probing (`~/.local/bin/minecraft-backup`), omit `"Backup script missing"` from health issues, and report healthy standalone backup status based on snapshots, disk space, and actual errors. Preserved strict script existence checks for `systemd_user` profiles with a configured backup unit.
- **Standalone Backup Mode UI Clarity:** Added `set_backup_mode()` on `BackupsPage` and `OverviewPage` (wired from `MainWindow`) so built-in standalone backup mode displays `Standalone` / `Built-in` / `Not required (built-in standalone backup)` instead of misleading `Missing` script or `UNKNOWN` systemd labels.
- **Regression Tests & Patch Metadata:** Added focused standalone vs systemd missing-script regression tests in `tests/test_backup.py` and bumped patch version metadata to `1.1.1`.

## [1.1.0] - 2026-12-30 (Prepared — `feat/v1.1.0-appimage`)

### Added & Polished
- **Automated Linux AppImage Packaging:** Added PyInstaller onedir spec (`packaging/zephyr.spec`) excluding unused heavy Qt modules (`QtWebEngine*`, `QtPdf*`, `Qt3D*`, `QtMultimedia`, `QtQuick`, `QtQml`, `QtCharts`, `QtDesigner`), AppImage assembly script (`packaging/build-appimage.sh` using `APPIMAGE_EXTRACT_AND_RUN=1` and generating `dist/SHA256SUMS.txt`), and GitHub Actions workflow (`.github/workflows/appimage.yml`) with headless smoke check, artifact upload, and automatic attachment to `v*` GitHub Releases.
- **Frozen-Bundle Icon & CLI Polish:** Added `resolve_app_icon_path()` supporting PyInstaller `_MEIPASS` bundles alongside source/editable installs without crashing when missing, and added `--version` handling in `zephyr.app.main()` for lightweight AppImage smoke checks.
- **Import Existing Server Backup Picker:** Added a **Browse...** folder picker button beside the optional **Backup Folder** field in `ImportServerDialog` so imported servers immediately surface existing snapshots.
- **Version Metadata & Docs:** Bumped version metadata to `1.1.0` across `__init__.py`, `pyproject.toml`, AppStream metadata, `CHANGELOG.md`, `README.md` (added **Download AppImage (Recommended for Linux)** section), and `tests/test_desktop_integration.py` (added frozen icon resolution and `ImportServerDialog` backup folder tests).

## [1.0.0] - 2026-12-30 (Prepared — `release/v1.0.0-final-polish`)

### Fixed & Polished
- **Checkbox Visibility on PySide6 6.12+ / KDE Plasma Wayland:** Added explicit `QCheckBox::indicator` rules (`16x16px`, `border-radius: 4px`, visible `#64748b` border unchecked, accent hover/fill states, and muted `#4b5563` disabled borders) in `src/zephyr/ui/styles/theme.py` so checkboxes remain crisp and unmistakable on dark themes.
- **Stable `v1.0.0` Release Metadata & Docs:** Promoted version metadata to `1.0.0` across `__init__.py`, `pyproject.toml`, AppStream metadata, `CHANGELOG.md`, `README.md`, and desktop integration tests; added a stylesheet regression test asserting explicit `QCheckBox::indicator` styling.

### Summary of First Stable Release (`v1.0.0`)
- Universal Linux Minecraft Host+Play Hub (`zephyr` CLI, `io.github.dhruvinkhant333.Zephyr` App-ID) supporting Paper, Fabric, and Vanilla (`managed_process` and `systemd_user` profiles), optional Adoptium JRE setup, Host+Play JVM tuning, curated SHA-512 Modrinth essentials, Tailscale & `playitd --ipc` tunnel safety gates, non-destructive Safe 1-Click World Restore with automatic rollback, Read-Only Crash Explainer & allowlisted live quick actions, lightweight localhost Idle Auto-Wake Proxy, and non-destructive legacy config migration.

## [0.6.0] - 2026-12-30 (Prepared — `refactor/pure-zephyr-identity`)

### Changed
- **Pure Zephyr Package, CLI & App-ID Migration:** Renamed Python package to `zephyr` (`src/zephyr/`), added `src/zephyr/main.py` with `zephyr = "zephyr.main:main"` in `pyproject.toml`, renamed bundled icon/desktop/AppStream files to `io.github.dhruvinkhant333.Zephyr`, and updated `QApplication` metadata (`setApplicationName("Zephyr")`, `setOrganizationName("Zephyr")`, `setDesktopFileName("io.github.dhruvinkhant333.Zephyr")`), desktop install/uninstall scripts (removing obsolete legacy desktop files cleanly), and GitHub Actions workflows.
- **Non-Destructive Config Migration:** Moved default XDG config directory from `~/.config/leoworld-control-center` to `~/.config/zephyr` for `settings.json`, `profiles.json`, `performance_history.json`, and `tunnels/`. Added symlink-safe, bounded `migrate_legacy_config_file()` (invoked only on default-path loads when target JSON is absent) that copies `settings.json` / `profiles.json` atomically without deleting the legacy directory.
- **Generic Default Unit & Folder Names:** Replaced hardcoded legacy defaults (`leoworld-26.4.service`, `leoworld-backup.service`, `leoworld-backup.timer`, `LeoWorld-26.4`) with generic defaults (`minecraft-server.service`, `minecraft-backup.service`, `minecraft-backup.timer`, `MinecraftServer`) while preserving full compatibility with any user-configured unit name in migrated `profiles.json`.
- **Branding & Version Metadata:** Updated active branding across `README.md`, `SECURITY.md`, `CONTRIBUTING.md`, `AGENTS.md`, AppStream metadata, and bumped version metadata to `0.6.0`. Historical `v0.1.0`–`v0.3.0` changelog entries remain unchanged as accurate history.

## [0.5.0] - 2026-12-30 (Prepared — `feat/v0.5-safe-restore`)

### Added
- **Batch 5A — Non-Destructive Safe 1-Click World Restore:** Added `SafeRestorePlan`/`SafeRestoreResult` (`models/restore.py`), `validate_safe_restore_plan()` + `SafeRestoreService` (`core/safe_restore.py`, single-worker `QThreadPool`), and `SafeRestoreConfirmDialog` (`ui/components/restore_confirm_dialog.py`). Re-validates stopped server, free port, non-symlink containment, `verify_backup_snapshot()` (including MC 26.x layout), and destination disk headroom; atomically moves the live directory aside to `.pre-restore-<YYYYMMDD-HHMMSS>`; copies via allowlisted `cp -a --reflink=auto -T --`; and automatically rolls back on copy failure. Wired into both `BackupsPage` (Simple Mode **Restore Selected...**) and `RestorePage` (Advanced Mode **Run Safe Restore...**, keeping manual CLI recovery steps intact).
- **Batch 5B — Read-Only Crash Explainer & Allowlisted Live Quick Actions:** Added `CrashAnalysis` (`models/crash.py`), bounded symlink-safe `analyze_server_crash()` (`core/crash_explainer.py`, `256 KiB` cap per file, `redact_sensitive_text()` on every excerpt), and `CrashExplainerDialog` (`ui/components/crash_dialog.py`). Added parameterless hardcoded stdin actions `send_save_all()` and `send_list_players()` alongside `send_whitelist_reload()` in `ManagedServerRunner`, wired into `OverviewPage` (**Diagnose Issue**, **Save World**) and `ConsolePage` (allowlisted Quick Actions bar while preserving read-only `journalctl` mode for `systemd_user` profiles).
- **Batch 5C — Lightweight Idle Auto-Wake Proxy (`lazymc` Pattern):** Added backward-compatible `auto_wake_enabled` (default `False`), `auto_wake_whitelist_only` (default `True`), and `auto_wake_cooldown_seconds` (clamped `10..300`, default `30`) to `AppSettings` and `SettingsPage`, `AutoWakeStatus` (`models/session.py`), pure Minecraft Java packet helpers, symlink-safe `is_player_allowed_to_wake()`, and localhost-only `QTcpServer` `AutoWakeProxyService` (`core/auto_wake.py`, `127.0.0.1`, buffer/connection/idle limits). Displays sleeping MOTD, checks whitelist, immediately releases the port before emitting `wake_requested`, and coordinates unconditional `stop_listening()` before manual starts, restarts, profile switches, restores, and app shutdown.
- **Version Metadata:** Bumped version metadata from `0.4.1` to `0.5.0` across `__init__.py`, `pyproject.toml`, AppStream metadata, `CHANGELOG.md`, `README.md`, and desktop metadata tests.

## [0.4.1] - 2026-12-30

### Added & Changed
- **Safe Standalone Backup Retention:** Added backward-compatible `standalone_backup_retention` (default `7`, validated/clamped `0..100`, where `0` = keep all / disabled) to `AppSettings`, `SettingsPage` (**Standalone Backup Retention** spinbox), and `MainWindow` wiring without altering `systemd_user` (`leoworld-backup.service`) behavior.
- **Retention Pruning Helper:** Added `prune_old_standalone_snapshots(backup_root, keep_count, protected_path)` in `core/standalone_backup.py` to prune only the oldest direct, non-symlink `YYYYMMDD-HHMMSS` directories strictly inside `backup_root.resolve()` after a successful `cp` exit `0`, never deleting `protected_path` or non-matching entries, and reporting pruned counts in `StandaloneBackupResult.message`.
- **Repo Branding & URL Sync:** Replaced `LeoWorld Control Center` with `Zephyr` in `CODE_OF_CONDUCT.md` and synced public GitHub repository URLs to `https://github.com/dhruvinkhant333/Zephyr` in `pyproject.toml`, `README.md`, `SECURITY.md`, `packaging/org.leoworld.ControlCenter.metainfo.xml`, and `.github/ISSUE_TEMPLATE/config.yml` while preserving package (`leoworld_control_center`), CLI (`leoworld-cc`), and desktop App-ID (`org.leoworld.ControlCenter`) compatibility.
- **Version Metadata:** Bumped version metadata from `0.4.0` to `0.4.1`.

## [0.4.0] - 2026-12-29 (Prepared — `feat/v0.4-universal-zephyr`)

### Highlights
- **Zephyr Rebrand & Host+Play Hub:** Calm 4-tab Simple Mode default with 1-click Advanced Mode revealing all 10 diagnostic tabs; readiness badges, Host Free RAM headroom guard, hardware presets, **Invite Friends** guide, session automation (**Keep-Awake**, **Auto-Stop on Empty**, **Backup on Stop**), and safe atomic `server.properties` / `whitelist.json` editing.
- **Universal Server Profiles (Batch 4A):** Immutable `ServerProfile` model & validators (`models/profile.py`), atomic `ProfileManager` (`profiles.json`, auto-seeding legacy defaults), symlink-safe `inspect_server_directory()`, dynamic service decoupling across all core services, `enforce-secure-profile` safe toggle, sidebar profile switcher, and `ImportServerDialog`.
- **Direct Managed Java Runner & JVM Presets (Batch 4B):** Auto-Java runtime discovery & MC-to-Java version mapping (`core/java_runtime.py`), `host_play_zgc` / `aikar_g1gc` / `minimal` presets (with safe G1GC fallback), `ManagedServerRunner` (`core/managed_runner.py`) with EULA/JAR/symlink checks, optional unprivileged `nice` priority, live redacted stdout/stderr console, allowlisted `whitelist reload`, and shutdown/profile-switch guards.
- **Create Server Wizard & Curated Modrinth Essentials (Batch 4C):** Stdlib-only HTTPS + hash-verified `core/downloads.py` (`tarfile(..., filter="data")` JRE extraction), Paper Fill v3 / Fabric Meta v2 / Vanilla Piston Meta v2 (SHA-1 labeled) / Adoptium Temurin v3 resolvers, `CreateServerDialog` (mandatory unchecked EULA gate), and 6 curated Modrinth essentials (`lithium`, `ferrite-core`, `geyser`, `floodgate`, `easyauth`, `skinsrestorer`) with SHA-512 verification and safe removal.
- **Built-in `playitd --ipc stdio` Tunnel, Standalone Reflink Backups & UI Polish (Batch 4D):** Per-profile `PlayitTunnelService` (`0o700` dirs, never reads `playit.toml`, enforces offline-mode whitelist safety gate), `StandaloneBackupService` (`cp -a --reflink=auto -T` + **Back Up Now** on `BackupsPage`), unified **Backup on Stop** routing, crisp sidebar `+` button padding, clean KDE window title (`Host+Play Hub — Zephyr`), and `245` passing offline headless pytest tests.

### Earlier Host+Play Hub Work (Batches 1–3, included in `0.4.0`)

### Batch 1 — Core Reliability, Redaction & Host+Play Foundation
- Routed `SystemdClient` exclusively through `AsyncCommandRunner` with per-command timeout isolation and added `SystemdClient.cleanup()`.
- Fixed unexpected-stop notification tracking across `active -> deactivating -> inactive` transitions in `NotificationService`.
- Unified secret redaction via `redact_sensitive_text()` in `core/process.py` across logs (history & live follow), notifications, and player journal parsing.
- Debounced `PerformanceHistoryService` disk writes with a dirty flag and 60s flush interval (plus guaranteed flush on `cleanup()` and `clear_history()`).
- Added read-only host RAM parsing (`/proc/meminfo`), Host+Play headroom checks, and explicit `ServerReadiness` classification (`models/performance.py`, `models/server_status.py`, `core/host_resources.py`).

### Batch 2 — Simple/Advanced Mode, Host+Play Session Hub & Safe Config Writer
- Added backward-compatible `ui_mode`, `hardware_profile`, and `host_ram_warn_gib` preferences in `AppSettings` and `SettingsPage`.
- Added accessible **Advanced Mode** toggle in `SidebarNav` defaulting to a 4-tab Simple Mode while revealing all 10 tabs in Advanced Mode.
- Upgraded `OverviewPage` into the **Play Session Hub** with readiness badge, Host Free RAM headroom indicator + pre-start warning, Hardware Preset badge, and **Copy Join Address** (`Private Tailnet` vs `Local-Only`).
- Added `models/config_edits.py` and `core/config_writer.py` enforcing preview, confirmation, `.pre-change` backup, `O_NOFOLLOW` symlink guards, atomic `os.replace()`, and verification for safe `server.properties` tuning and exact-case `whitelist.json` Add/Remove.

### Batch 3 — Bug Fixes, Tiered/Idle Polling, Session Automation & Crossplay Invite Guide
- Fixed Minecraft 26.x backup verification (`world/dimensions/minecraft/overworld/region/`) while keeping symlink-escape protections.
- Fixed GNU `du` subtree skipping by switching `BackupService` to single-root `du -d 3 -B1 <root>`.
- Fixed `"Preview && Apply Tuning"` button mnemonic escaping on `SettingsPage`.
- Added tiered heavy-scan polling (`>= 90s` cadence + tab/manual refresh) and idle-aware throttling (`>= 30s` when minimized/inactive).
- Polished Simple vs Advanced separation on `OverviewPage`, `PlayersPage` (Online Players & Friends Whitelist moved to top), and `SettingsPage` without removing any Advanced controls.
- Added `KeepAwakeGuard` (`systemd-inhibit`), `EmptyServerTracker` (SLP-verified countdown), `BackupOnStopCoordinator`, and `SystemdClient.trigger_backup()` (`leoworld-backup.service` only).
- Added read-only filename-based GeyserMC detection (`core/crossplay.py`) and accessible `InviteFriendsDialog` with Tailscale, `playit.gg` + offline-mode whitelist safety warning, crossplay TCP/UDP notes, and integrated-GPU tips.

## [0.3.0] - Prepared (Pending Owner Commit, Tag & Public History)

### Stage 1 — Remote Access Foundation (Read-Only)
- Added `RemoteAccessAssessment` and `RemoteAccessState` typed posture classification in `models/diagnostics.py` and `core/remote_access.py`.
- Extended `NetworkService` to inspect `tailscale serve status --json` (raw TCP forwarding rules, targets, `AllowFunnel` exposure checks) and `firewalld` zones without mutating Tailscale or firewall state.
- Upgraded `NetworkPage` and `OverviewPage` with clear distinction between localhost listening, private tailnet Serve forwarding, unavailable remote access, Funnel public exposure warnings, and LAN bind hazards.

### Stage 2 — Read-Only Player & Access Identity Visibility
- Added `models/players.py`, `core/players.py`, and `PlayersPage` (`Alt+5`) distinguishing live Server List Ping samples from bounded historical journal join/leave sessions.
- Implemented read-only inspection of `whitelist.json`, `ops.json`, and `usercache.json` with offline-mode UUIDv3 computation (`UUID("OfflinePlayer:" + exactCase)`), owner-confirmed identity tracking, and username-casing conflict warnings.
- Enforced strict path exclusion and symlink guards preventing any read of authentication mod files (`offline-utils-auth.json`, `offline-utils.json`) and redacting `/login` / `/register` commands during journal parsing.

### Stage 3 — Performance History & Overload Alerts
- Added `models/performance.py`, `core/performance_history.py`, `ui/components/sparkline.py`, and `PerformancePage` (`Alt+3`).
- Implemented monotonic-interval CPU utilization vs cumulative CPU time, cgroup current/peak memory tracking, restart and backup correlation events, bounded local JSONL retention, configurable thresholds, and sustained hysteresis overload + recovery detection.

### Stage 4 — Backup Intelligence & Restore Preflight (Read-Only)
- Added `core/backup_verify.py` and extended `models/backup_status.py`, `BackupsPage`, and `RestorePage`.
- Implemented read-only snapshot structural inspection (`full_server_nested`, `full_server_direct`, `world_only`) with symlink escape protection, `O_NOFOLLOW`/`fstat` bounded metadata reads, `.mca` file validation, and strict `stat`/`lstat`-only checks for auth config files.
- Built non-destructive restore preflight assessment (verified structure, service stopped, port `25565` free, target filesystem headroom/cross-FS check, destination collision checks including symlinks/files, and `shlex.quote`-escaped non-destructive CLI recovery steps).

### Stage 5 — Desktop Notifications, Async Verification & UX Polish
- Added `models/notifications.py` and `core/notifications.py` (`NotificationService`) with monotonic cooldowns, per-event deduplication, recovery re-arming, secret redaction, optional system tray fallback, and intentional-stop alert suppression.
- Upgraded `BackupVerificationService.verify_entries_async()` to run snapshot checks off the Qt UI thread using a single-worker `QThreadPool`.
- Extended `AppSettings` (`models/settings.py`) and `SettingsPage` with backward-compatible notification preferences, updated page keyboard shortcuts (`Alt+1`–`Alt+0`, `Ctrl+R`, `F5`), and integrated a collapsible Recent Alerts card into `OverviewPage`.

### Repository Foundation & GitHub Readiness
- Added structured documentation under `docs/` (Product Charter/Roadmap/Requirements, Architecture specs, Compatibility Matrix, Engineering Journal, Python Skill Matrix, and ADRs).
- Added community/CI scaffolding (`CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `AGENTS.md`, GitHub issue/PR templates, and `.github/workflows/{tests,lint,build}.yml`).

---

## 0.2.0 - Desktop Experience & Private Remote-Access Design

- **Native Fedora KDE Integration**: Added custom SVG icon (`org.leoworld.ControlCenter.svg`), Wayland/KDE desktop file ID (`org.leoworld.ControlCenter`), XDG `.desktop` launcher, AppStream `.metainfo.xml`, `package-data` configuration, user-only single-instance window activation (`SingleInstanceGuard`), and safe `~/.local/share` install/uninstall scripts.
- **Server & Process Diagnostics**: Added `ServerDiagnosticsService` for read-only Java process health (`ps`), systemd cgroup memory/CPU/task/restart metrics, and non-blocking localhost Server List Ping (`QTcpSocket`) player count.
- **Backup Monitoring Enhancements**: Added read-only `leoworld-backup.service` journal run history parsing, retention breakdown, snapshot storage trends, and backup health diagnostics.
- **UI & Accessibility Polish**: Fixed `MetricTile` subtitle label parenting so subtitle updates stay inside their cards rather than creating floating `QLabel` windows; added server health metric tiles on Overview and Server pages, backup health/history views on Backups, Tailscale Serve & `firewalld` read-only status on Network, and keyboard shortcuts (`Alt+1`..`Alt+8`, `Ctrl+R`, `F5`).
- **Private Remote-Access Architecture**: Documented verified host baseline, Fedora Workstation firewall interaction, backup port-25565 safety interaction, and recommended private tailnet access options in `docs/REMOTE_ACCESS_ARCHITECTURE.md`.

## 0.1.0 - Complete v0.1.0 Implementation

- Added modular `models/`, `core/`, and `ui/` architecture (`navigation.py`, `styles/`, `components/`, and `pages/`).
- Implemented functional sidebar navigation with `QStackedWidget` across Overview, Server, Live Console, Backups, Restore, Storage, Network, and Settings pages.
- Fixed stylesheet label background inheritance and introduced cohesive `Obsidian Dark` and `Slate Dark` themes with status badges, semantic banners, and responsive scrollable pages.
- Added structured `OperationResult` outcomes and `leoworld-backup.service` inspection to `SystemdClient`.
- Added read-only `JournalLogClient` (`journalctl --user -u leoworld-26.4.service`) with history, live follow, pause/resume, search filtering, and safe process cleanup.
- Added read-only `BackupService`, `StorageService` (df/findmnt/Btrfs), `NetworkService` (Tailscale/`ss`), `server.properties` offline-mode security warning, loopback vs remote Tailscale reachability distinction, and atomic `SettingsManager` XDG JSON preferences.
- Expanded automated pytest suite covering parsers, lifecycle safety, navigation, settings persistence, and UI state updates.
