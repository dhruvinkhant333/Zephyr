# Zephyr Future Roadmap & Reference Notes

> **Status:** Reference notes saved at `v1.3.0` (`dev`, `2027-01-02`). Features listed under **Planned Future Features** are proposals — not yet implemented or scheduled for a specific release.

---

## 1. Current Capability Matrix (`v1.3.0` vs. PocketMC / MineServe / auto-mcs)

| Capability | Zephyr `v1.3.0` | PocketMC | MineServe | auto-mcs |
| --- | --- | --- | --- | --- |
| Start / Stop / Restart | Yes (`managed_process` + `systemd_user`) | Yes | Yes | Yes |
| Server Installer | Yes (Paper, Fabric, Vanilla + optional Adoptium JRE) | Yes | Yes | Yes |
| Multiple Server Types | Partial (Paper, Fabric, Vanilla) | Yes | Yes | Yes |
| Multiple Instances | Profile switcher (one active managed runner at a time) | Yes | Yes | Yes (simultaneous) |
| Live Console | Yes (redacted output + allowlisted quick actions) | Yes | Yes | Yes |
| Game Commands | Allowlisted only (`save-all`, `whitelist reload`, `list`) | Yes (freeform) | Yes (freeform) | Yes (freeform) |
| Player Admin | Whitelist Add/Remove + offline identity/case checks | Basic–Full | Basic–Full | Full (kick/ban/op/gamemode) |
| Mods / Plugins | Curated essentials (6 SHA-512 verified Modrinth add-ons) | Limited / varies | Yes | Yes |
| Modpacks | Not yet | No | Varies | Yes (`.mrpack`/CurseForge) |
| CPU / RAM Monitoring | Yes (`/proc/<pid>`, host-normalized CPU %, RSS, threads) | Yes | Yes | Yes |
| Historical Performance | Yes (bounded local charts, overload alerts, tick correlation) | Limited | Limited | Limited |
| Backup Verification | Yes (read-only structural check for classic + MC 26.x + `.tar.gz`) | No / basic | No / basic | Basic |
| Automated Backups | On-stop + `systemd_user` timer + custom policy (World-Only, `.tar.gz`, GiB cap) | Basic | Scheduled | Scheduled |
| Safe Restore | Yes (atomic `.pre-restore` safety copy + rollback on failure) | Basic | Basic | Yes |
| Public Tunnels | Yes (`playitd --ipc` 1-click auto-off + offline whitelist gate) | Varies | Varies | Yes (`playit.gg`) |
| Remote Web Admin | No (desktop local-first only) | Web / LAN | Yes | No (desktop) |
| Native Fedora KDE Integration | Yes (PySide6/Qt 6, AppImage, `systemd-inhibit`, tray, dark themes) | No | No | No |

> *Comparison reflects general public positioning of each tool at the time these notes were saved; exact feature sets evolve by release.*

---

## 2. Zephyr's Core Strengths (Do Not Regress)

1. **Host+Play Laptop Intelligence** — Live `/proc/meminfo` free RAM headroom guard before launch, generational ZGC with `SoftMaxHeapSize` on Java 21+, **Keep-Awake** (`systemd-inhibit`), **Auto-Stop on Empty** (SLP-verified countdown), and lightweight localhost **Auto-Wake on Join**.
2. **Security & Privacy-First Architecture** — Zero `sudo` and zero `shell=True` execution (strict `AsyncCommandRunner` allowlist), hard auth-secret isolation (`offline-utils-auth.json`, `playit.toml` never read/logged), **Strict Privacy Mode** (zero Tailscale CLI calls, hidden Tailnet IPs), and an enforced offline-mode whitelist guard before `playit.gg` tunnels can start.
3. **Bulletproof Backup & Restore Safety** — Btrfs reflink awareness (`cp -a --reflink=auto -T`), user-controlled **World-Only** scope, custom excludes, **`.tar.gz`** compression, optional **GiB storage cap** with safe oldest-first pruning, read-only structural verification, guarded **Delete Selected...**, and atomic `.pre-restore` safety copy with automatic rollback on restore failure.
4. **Honest Performance Telemetry** — Host-core normalized CPU % (eliminating false multi-core overload alarms), 30-second startup warm-up grace window, RAM-scaled default thresholds for high-RAM managed profiles, and journal/console tick-overload correlation.
5. **Progressive-Disclosure UX** — Calm **Simple Mode** by default, built-in plain-language **User Guide** visible in both modes, contextual controls placed where they belong, and collapsed **`CollapsibleSection`** drawers for advanced technical diagnostics.

---

## 3. Planned Future Features (Where Other Panels Are Ahead)

1. **Full Mod & Plugin Manager**
   - *How It Will Work:* Modrinth and Hangar API search filtered by the active profile's Minecraft version and loader (`mods/` vs. `plugins/`), 1-click SHA-512 verified installation, automatic dependency resolution/install, safe `.jar` ↔ `.jar.disabled` toggle without deleting user files, and an update checker with pre-update backup reminders.

2. **Modpack Installer & Safe Updater**
   - *How It Will Work:* `.mrpack` and CurseForge modpack import and browser, strict manifest parsing (size, path-traversal, and HTTPS allowlist checks), `overrides/` extraction into a fresh isolated profile, and manifest-diff safe updates that take a pre-update backup snapshot before modifying mods or configs.

3. **Multi-Server Type Installer & In-Place Updater**
   - *How It Will Work:* Official API integrations for **Paper**, **Purpur**, **Fabric**, **Forge**, **NeoForge**, **Vanilla**, and **Velocity** with version/build picker, hash verification, and 1-click safe upgrades preceded by an automatic pre-upgrade backup snapshot.

4. **Opt-In Operator Console & Full Player Controls**
   - *How It Will Work:* An explicit opt-in **Operator Mode** toggle unlocking guided **Kick**, **Ban / Unban**, **Op / De-op**, **Gamemode**, and **Broadcast** actions (each confirmed and audited), plus an optional Advanced command input bar with command history (`↑` / `↓`) and tab autocomplete — preserving allowlist-only safety by default.

5. **In-App Scheduled Backups (Hot & Cold Cron)**
   - *How It Will Work:* A built-in scheduler inside Zephyr (no external `systemd` timer required). When the server is stopped, it runs a direct cold snapshot. When running, it executes a safe hot-backup sequence (`save-off` → `save-all flush` → wait for save confirmation → snapshot → guaranteed `save-on` in a `finally` block).

6. **Simultaneous Multi-Instance Support**
   - *How It Will Work:* Refactor from a single active runner to a per-profile runner map (`dict[profile_id, ManagedServerRunner]`), with automatic port-conflict detection, a combined Host RAM budget warning across all running instances, and live status dots inside the sidebar profile switcher.

7. **Optional Remote Web / Mobile Companion**
   - *How It Will Work:* An opt-in lightweight local web server (**default OFF**), binding strictly to `127.0.0.1` or an explicitly chosen Tailnet interface with bearer-token / QR pairing, exposing mobile-friendly Start/Stop, Live Console, Whitelist, and Backups controls without cloud relays.

8. **Smart Crash Analyzer & Performance Profiler Integration**
   - *How It Will Work:* Expand the bounded, redacted analyzer over `crash-reports/` and `logs/latest.log` to pinpoint culprit mods, conflicting mixins, and Java version mismatches in plain English, alongside optional **Spark** mod/plugin integration for detailed TPS / MSPT profiling breakdowns.
