# Changelog

## 0.1.0 - Complete v0.1.0 Implementation

- Added modular `models/`, `core/`, and `ui/` architecture (`navigation.py`, `styles/`, `components/`, and `pages/`).
- Implemented functional sidebar navigation with `QStackedWidget` across Overview, Server, Live Console, Backups, Restore, Storage, Network, and Settings pages.
- Fixed stylesheet label background inheritance and introduced cohesive `Obsidian Dark` and `Slate Dark` themes with status badges, semantic banners, and responsive scrollable pages.
- Added structured `OperationResult` outcomes and `leoworld-backup.service` inspection to `SystemdClient`.
- Added read-only `JournalLogClient` (`journalctl --user -u leoworld-26.4.service`) with history, live follow, pause/resume, search filtering, and safe process cleanup.
- Added read-only `BackupService`, `StorageService` (df/findmnt/Btrfs), `NetworkService` (Tailscale/`ss`), `server.properties` offline-mode security warning, loopback vs remote Tailscale reachability distinction, and atomic `SettingsManager` XDG JSON preferences.
- Expanded automated pytest suite covering parsers, lifecycle safety, navigation, settings persistence, and UI state updates.
