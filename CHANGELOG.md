# Changelog

All notable changes to **LeoWorld Control Center** are documented in this file.

> **Governance Note:** Released entries correspond to committed tags/baselines (`0.1.0`, `0.2.0`). Work under `0.3.0 (Prepared)` reflects the active `v0.3` implementation on `feature/v0.3-secure-remote-platform`, which has prepared release metadata (`MIT` license approved with [`LICENSE`](LICENSE) under `LeoWorld`) and remains pending public-history construction, commit, tag, and owner publication approval.

## [Unreleased] — `feat/v0.4-universal-zephyr` (Batches 4A–4D)

### Batch 4A — Universal Server Profiles & `enforce-secure-profile`
- Added immutable `ServerProfile` model and strict validators (`models/profile.py`), atomic `ProfileManager` (`profiles.json`, auto-seeding legacy defaults), and symlink-safe `inspect_server_directory()` (`core/profiles.py`).
- Decoupled `SystemdClient`, `JournalLogClient`, `NetworkService`, `BackupService`, `StorageService`, `PlayerInventoryService`, `backup_verify.py`, and `remote_access.py` from hardcoded single-server unit/port assumptions.
- Added `enforce-secure-profile` parsing, atomic editing, and Simple/Advanced UI toggle + offline-mode warning.
- Added sidebar server profile switcher + `ImportServerDialog` with stale-state clearing on profile switches.

### Batch 4B — Direct Managed Java Server Runner & JVM Presets
- Extended `ServerProfile` backward-compatibly with `server_jar`, `java_path`, `min_ram_mib`, `max_ram_mib`, `jvm_preset`, `cpu_nice`, and `minecraft_version`.
- Added `models/runtime.py` and `core/java_runtime.py`: version parsing, MC-to-Java mapping, runtime deduplication/selection, `host_play_zgc` / `aikar_g1gc` / `minimal` JVM flag builder (with safe G1GC fallback), and symlink-safe `detect_server_jars()`.
- Added `ManagedServerRunner` (`core/managed_runner.py`) with EULA/JAR/symlink pre-launch checks, optional `nice -n`, redacted stdout/stderr streaming, graceful `stop\n` → `SIGTERM` → `SIGKILL` shutdown, `restart`, strictly allowlisted `send_whitelist_reload()`, and `cleanup()`.
- Wired `managed_process` lifecycle, live console mode switching, runtime/JVM tuning card, profile-switch blocking, and close-exit prompt into `MainWindow`, `ConsolePage`, `ImportServerDialog`, and `SettingsPage`.

### Batch 4C — Create New Server Wizard & Curated Modrinth Essentials
- Added `models/provisioning.py`, stdlib-only HTTPS/hash-verified `core/downloads.py` (with `tarfile(..., filter="data")` tar-slip-safe JRE extraction), `core/server_creator.py` (Paper Fill v3, Fabric Meta v2, Vanilla Piston Meta v2 with SHA-1 labeling, Adoptium Temurin v3), and `core/modrinth_addons.py` (6 curated essentials with SHA-512 verification and safe removal).
- Added accessible `CreateServerDialog` (mandatory unchecked EULA gate) and `AddonsDialog` (*Boosters & Add-ons* / *Modrinth Essentials*), wired via on-demand sidebar `+` menu (`Create New Server...` / `Import Existing Server...`) and `OverviewPage`.

### Batch 4D — Built-in `playitd --ipc stdio` Tunnel, Standalone Reflink Backups & UI Fixes
- Fixed blank sidebar `+` button padding/sizing (`ui/navigation.py`) and duplicate KDE window title (`"Host+Play Hub"`, `ui/main_window.py`).
- Added `models/tunnel.py` and `core/playit_tunnel.py` (`find_playit_binary`, `evaluate_tunnel_safety_gate`, secret-scrubbing `parse_playit_ipc_line`, and per-profile `PlayitTunnelService` using `0o700` dirs without reading `playit.toml`).
- Added `core/standalone_backup.py` (`cp -a --reflink=auto -T` via allowlisted `AsyncCommandRunner`, refusing running server, listening port, symlinked paths, low disk, or overwriting existing snapshots).
- Wired tunnel controls/safety gate into `InviteFriendsDialog` and `OverviewPage` (`Public Tunnel (playit.gg)` / `Tunnel Active` pill), unified **Backup on Stop** across `systemd_user` and `managed_process`, and added confirmed **Back Up Now** button on `BackupsPage`.

## [Unreleased] — `feat/host-play-hub` (Batches 1–3)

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
