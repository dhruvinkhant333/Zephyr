# Project Handoff & Readiness State

> Snapshot reflecting exact workspace status before publication or `v0.4` planning.

---

## 1. Repository & Git Baseline

- **Branch:** `feature/v0.3-secure-remote-platform` (created from verified `v0.2.0` commit `0ef1bf8`)
- **Upstream / Remotes:** None configured yet (`git remote -v` empty; zero tags; zero commits created beyond `0ef1bf8`)
- **Latest Verified Local Test Run:** `127 passed` (`QT_QPA_PLATFORM=offscreen`), `compileall` exited `0`, `git diff --check` exited `0`.

## 2. What Is Implemented vs Under Review vs Planned

| Scope | Status | Notes |
|---|---|---|
| `v0.1.0` – `v0.2.0` baseline | **Committed (`master` / `0ef1bf8`)** | Desktop integration, core `systemd`/`journalctl`/`df`/`btrfs`/`tailscale` read-only services, guarded start/stop/restart |
| `v0.3` Stages 1–5 | **In Review (uncommitted)** | Remote access posture, read-only players & offline UUIDv3 checks, performance history/sparklines, async backup verification & restore preflight, desktop alerts & settings migration |
| Repo Foundation & CI | **Added (uncommitted)** | Product/Architecture/Development docs, GitHub workflows, templates, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `AGENTS.md` |
| `v0.4` – `v1.0` | **Planned** | Independent service/privacy profiles, universal `ServerProfile` + `ServerAdapter`, Gameplay Studio/Builder Mode, MSMP, multi-server ops |

## 3. Public-Release Blockers Requiring Owner Decision

1. **Git History & Private Host Identifiers:** Committed `0ef1bf8` (`docs/REMOTE_ACCESS_ARCHITECTURE.md`) and `v0.3` code/tests still contain host-specific strings (private tailnet IP/DNS examples, real host path defaults, real host interface name, owner Minecraft username/UUID fixtures). Decide whether to sanitize committed history / test fixtures before creating a public GitHub remote.
2. **License Alignment:** Both `pyproject.toml` and `packaging/org.leoworld.ControlCenter.metainfo.xml` declare `MIT` from `v0.2.0`, whereas no `LICENSE` file exists and repository licensing is marked **Undecided**.
3. **Commit & Tag Authorization:** Nothing has been staged, committed, tagged, or pushed. Owner review required before creating the `v0.3.0` release commit or GitHub repository.
