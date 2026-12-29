# Server Compatibility Matrix

> **Honest Compatibility Policy:** Capabilities listed as **Supported (`v0.4.0`)** are backed by running code and offline automated tests (`245` passing headless pytest tests). Targets marked **Planned** require additional adapters (`v0.5+`) and are **not** supported yet.

---

## 1. Current Support Status

| Implementation / Edition | Version Scope | Status | Verified Capabilities | Known Limitations & Constraints |
|---|---|---|---|---|
| **Paper (Java Edition)** | Modern releases (`1.18+`, `1.20.5+`, `1.21.x`) | **Supported (`v0.4.0`, `managed_process` & `systemd_user`)** | Create Server Wizard (PaperMC Fill v3 + SHA-256); Import Existing Server; `ManagedServerRunner` (ZGC/Aikar/Minimal JVM presets + auto-Adoptium JRE); redacted live console + `whitelist reload`; curated Modrinth `plugins/` (`geyser`, `floodgate`, `skinsrestorer`); standalone reflink backups; `playitd` tunnel with whitelist safety gate | Live API downloads and real `playitd` IPC schemas have not yet been smoke-tested against every upstream release; automated world restore remains intentionally disabled |
| **Fabric (Java Edition)** | Modern releases (`1.18+`, `1.21.x`, `26.x`) | **Supported (`v0.4.0`, `managed_process` & `systemd_user`)** | Create Server Wizard (Fabric Meta v2); Import Existing Server; legacy `systemd --user` profile preserved as auto-seeded default; `ManagedServerRunner` + journal console; Minecraft 26.x & classic backup verification; curated Modrinth `mods/` (`lithium`, `ferrite-core`, `geyser`, `floodgate`, `easyauth`, `skinsrestorer`); standalone reflink backups | Offline-mode auth mod credential files (`offline-utils-auth.json`) are strictly excluded/never read; automated world restore intentionally disabled |
| **Vanilla Java Edition** | Modern releases | **Supported (`v0.4.0`, `managed_process` & `systemd_user`)** | Create Server Wizard (Mojang Piston Meta v2, SHA-1 verified & labeled); Import Existing Server; `ManagedServerRunner` + live redacted console; atomic `server.properties` & `whitelist.json` editing; standalone reflink backups; `playitd` tunnel | Mod/plugin add-ons are honestly marked incompatible on Vanilla servers (use Fabric or Paper for Modrinth Essentials) |
| **Purpur / Spigot** | Java Edition | **Planned (`v0.5+`)** | *Not directly provisioned* (existing folders can be imported manually via `ImportServerDialog` as Java JARs) | Dedicated version APIs and loader-specific diagnostics are not yet implemented |
| **Forge / NeoForge** | Modded Java Edition | **Planned (`v0.5+`)** | *Not implemented* | Installer execution and world-scoped `serverconfig/*.toml` handling require dedicated adapters |
| **Bedrock Dedicated Server (BDS)** | Linux native Bedrock | **Planned (`v0.5+`)** | *Not implemented* | Uses RakNet UDP query, `allowlist.json`, `permissions.json`, and XUIDs (mobile Bedrock friends can join Java servers via curated GeyserMC + Floodgate) |

---

## 2. Transport & Feature Matrix

| Feature | Current (`v0.4.0`) | Planned (`v0.5+`) |
|---|---|---|
| Profile management | Atomic `profiles.json` registry (`Create` & `Import` wizards, sidebar switcher) | Multi-server concurrent dashboards (`v0.8`) |
| Process supervision | `systemd --user` **and** direct `ManagedServerRunner` (`QProcess`, `nice -n`) | Expanded supervisor integrations |
| Console stream | Read-only `journalctl` (`systemd_user`) or redacted stdout/stderr (`managed_process`) | Structured log filtering & event timelines |
| Config & whitelist edits | Diff-previewed, backed-up atomic `server.properties` (incl. `enforce-secure-profile`) & exact-case `whitelist.json` + live `whitelist reload` | Full Gameplay Studio & Builder Mode (`v0.6`) |
| Friend access & tunnels | Tailscale Serve/Funnel posture inspection + built-in `playitd --ipc stdio` controller with offline-mode whitelist safety gate | Authorized private remote administration (`v0.9`) |
| World backup & restore | `leoworld-backup.service` (`systemd_user`), `cp -a --reflink=auto -T` (`managed_process`), **Back Up Now**, **Backup on Stop**, 26.x/classic verification & CLI recovery guide | Guided non-destructive restore workflows |
