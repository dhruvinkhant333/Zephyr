# Changelog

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
