# Project Handoff & Readiness State

> Snapshot reflecting exact repository status for Zephyr `v0.4.0` release preparation.

---

## 1. Repository & Git Baseline

- **Branch:** `feat/v0.4-universal-zephyr`
- **Version Metadata:** `0.4.0` (`src/leoworld_control_center/__init__.py`, `pyproject.toml`, `packaging/org.leoworld.ControlCenter.metainfo.xml`)
- **Latest Verified Local Test Suite:** `245 passed` (`QT_QPA_PLATFORM=offscreen .venv/bin/pytest -v`), `compileall` exit `0`, `git diff --check` exit `0`.
- **Public Hygiene Audit:** Zero tracked `.bak*`, `settings.json`, `profiles.json`, `offline-utils-auth.json`, or `playit.toml` files; zero `/home/<user>` paths; only synthetic example addresses (`100.64.0.10`, `mc-host.example.ts.net`).
- **License:** MIT (`LICENSE` present, `Copyright (c) 2026 LeoWorld`).

## 2. Implementation Status

| Scope | Status | Notes |
|---|---|---|
| `v0.1.0` – `v0.2.0` baseline | **Committed tags** | Desktop integration, core `systemd`/`journalctl`/`df`/`btrfs`/`tailscale` read-only services, guarded start/stop/restart |
| `v0.3.0` foundation | **Committed on branch** | Remote-access posture, player & offline UUIDv3 visibility, performance sparklines/overload alerts, async backup verification & restore preflight, notifications |
| Host+Play Hub (Batches 1–3) | **Implemented & verified** | Zephyr rebrand, Simple/Advanced mode, Host Free RAM guard, atomic `config_writer.py`, session automation (`KeepAwakeGuard`, `EmptyServerTracker`, `BackupOnStopCoordinator`), tiered/idle polling, 26.x backup verification, `InviteFriendsDialog` |
| Universal Zephyr `v0.4.0` (Batches 4A–4D) | **Implemented & verified (release prep uncommitted)** | Universal `ServerProfile` registry, `ManagedServerRunner` + ZGC/Aikar presets, Create Server Wizard (Paper/Fabric/Vanilla + Adoptium JRE), curated SHA-512 Modrinth Essentials, `playitd --ipc stdio` tunnel with whitelist safety gate, standalone reflink backups, Wayland `+` button & title fixes |
| `v0.5`+ | **Planned** | Purpur/Forge/NeoForge/Bedrock Dedicated adapters, multi-server concurrent dashboards, Gameplay Studio, MSMP JSON-RPC |

## 3. Remaining Release Notes / Caveats Requiring Owner Action

1. **Interactive Smoke Testing:** Automated tests run 100% offline with mocks and synthetic scripts; run a quick live Wayland launch plus optional smoke checks against real Paper/Fabric/Vanilla/Adoptium/Modrinth endpoints and an installed `playitd` binary before publishing broadly.
2. **Commit, Tag & Push Authorization:** Release-prep edits are intentionally uncommitted; owner authorization is required before committing, tagging `v0.4.0`, or pushing to a remote.
