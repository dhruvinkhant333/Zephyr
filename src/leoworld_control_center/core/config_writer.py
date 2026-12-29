"""Safe, guarded, atomic writer for narrow server.properties and whitelist.json edits."""

from datetime import datetime
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import Callable
import uuid

from leoworld_control_center.core.players import (
    FORBIDDEN_AUTH_FILENAMES,
    MAX_JSON_FILE_BYTES,
    compute_offline_uuid,
)
from leoworld_control_center.core.server_config import read_server_config
from leoworld_control_center.models.config_edits import (
    LAPTOP_HOST_PLAY_PRESET,
    LAPTOP_RECOMMENDED_MAX_PLAYERS,
    MAX_MAX_PLAYERS,
    MAX_SIMULATION_DISTANCE,
    MAX_VIEW_DISTANCE,
    MIN_MAX_PLAYERS,
    MIN_SIMULATION_DISTANCE,
    MIN_VIEW_DISTANCE,
    VALID_DIFFICULTIES,
    ConfigDiffLine,
    ConfigWritePlan,
    ConfigWriteResult,
    SafeServerTuning,
)

EDITABLE_PROPERTY_KEYS = frozenset({
    "max-players",
    "view-distance",
    "simulation-distance",
    "difficulty",
    "white-list",
    "enforce-whitelist",
    "enforce-secure-profile",
})

ALLOWED_WRITE_FILENAMES = frozenset({
    "server.properties",
    "whitelist.json",
})

_MC_USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{1,32}$")


def _validate_server_dir_and_target(
    server_dir: Path,
    expected_filename: str,
) -> Path:
    if expected_filename.lower() in FORBIDDEN_AUTH_FILENAMES:
        raise ValueError(f"Refusing to access forbidden auth file: {expected_filename}")
    if expected_filename not in ALLOWED_WRITE_FILENAMES:
        raise ValueError(f"Target filename is not allowlisted for edits: {expected_filename}")

    base = Path(server_dir)
    try:
        base_st = os.lstat(base)
    except OSError as exc:
        raise ValueError(f"Server directory is unavailable: {exc}") from exc

    if stat.S_ISLNK(base_st.st_mode):
        raise ValueError("Refusing to write inside a symlinked server directory.")
    if not stat.S_ISDIR(base_st.st_mode):
        raise ValueError(f"Server path is not a directory: {base}")

    target = base / expected_filename
    if target.name.lower() in FORBIDDEN_AUTH_FILENAMES:
        raise ValueError(f"Refusing to access forbidden auth file: {target.name}")

    try:
        resolved_base = base.resolve(strict=True)
        resolved_parent = target.parent.resolve(strict=True)
    except OSError as exc:
        raise ValueError(f"Unable to validate target path: {exc}") from exc

    if resolved_parent != resolved_base:
        raise ValueError("Refusing path escaping the configured server directory.")

    try:
        target_st = os.lstat(target)
    except FileNotFoundError:
        return target
    except OSError as exc:
        raise ValueError(f"Unable to inspect target file: {exc}") from exc

    if stat.S_ISLNK(target_st.st_mode):
        raise ValueError(f"Refusing to modify symlinked file: {expected_filename}")
    if not stat.S_ISREG(target_st.st_mode):
        raise ValueError(f"Target is not a regular file: {expected_filename}")

    return target


def _safe_read_text(path: Path, max_bytes: int = MAX_JSON_FILE_BYTES) -> str:
    if path.name.lower() in FORBIDDEN_AUTH_FILENAMES:
        raise ValueError(f"Refusing to read forbidden auth file: {path.name}")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Target is not a regular file: {path.name}")
        if st.st_size > max_bytes:
            raise ValueError(f"File exceeds safe size limit ({max_bytes} bytes): {path.name}")
        chunks: list[bytes] = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > max_bytes:
            raise ValueError(f"File exceeds safe size limit ({max_bytes} bytes): {path.name}")
        return raw.decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def _create_pre_change_backup(
    target: Path,
    original_bytes: bytes,
    orig_mode: int,
    now_fn: Callable[[], datetime],
) -> Path:
    stamp = now_fn().strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-1", "-2", "-3", "-4", "-5"):
        candidate = target.parent / f"{target.name}.pre-change-{stamp}{suffix}"
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_EXCL
            | getattr(os, "O_NOFOLLOW", 0)
        )
        try:
            fd = os.open(str(candidate), flags, orig_mode & 0o777)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(original_bytes)
                handle.flush()
                os.fsync(handle.fileno())
            return candidate
        except Exception:
            try:
                candidate.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    raise RuntimeError(f"Unable to allocate unique backup filename for {target.name}.")


def _validate_int_range(name: str, value: int, minimum: int, maximum: int) -> str:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer.")
    if value < minimum or value > maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return str(value)


def _tuning_to_updates(
    tuning: SafeServerTuning,
    *,
    hardware_profile: str,
) -> tuple[dict[str, str], list[str]]:
    updates: dict[str, str] = {}
    warnings: list[str] = []

    if tuning.max_players is not None:
        updates["max-players"] = _validate_int_range(
            "max-players", tuning.max_players, MIN_MAX_PLAYERS, MAX_MAX_PLAYERS
        )
        if (
            hardware_profile == "laptop_host_play"
            and tuning.max_players > LAPTOP_RECOMMENDED_MAX_PLAYERS
        ):
            warnings.append(
                f"max-players={tuning.max_players} exceeds the recommended "
                f"{LAPTOP_RECOMMENDED_MAX_PLAYERS} players for the Host+Play Laptop preset."
            )

    if tuning.view_distance is not None:
        updates["view-distance"] = _validate_int_range(
            "view-distance", tuning.view_distance, MIN_VIEW_DISTANCE, MAX_VIEW_DISTANCE
        )

    if tuning.simulation_distance is not None:
        updates["simulation-distance"] = _validate_int_range(
            "simulation-distance",
            tuning.simulation_distance,
            MIN_SIMULATION_DISTANCE,
            MAX_SIMULATION_DISTANCE,
        )

    if tuning.difficulty is not None:
        diff = tuning.difficulty.strip().lower()
        if diff not in VALID_DIFFICULTIES:
            raise ValueError(
                f"difficulty must be one of: {', '.join(VALID_DIFFICULTIES)}."
            )
        updates["difficulty"] = diff

    if tuning.white_list is not None:
        if not isinstance(tuning.white_list, bool):
            raise ValueError("white-list must be a boolean.")
        updates["white-list"] = "true" if tuning.white_list else "false"

    if tuning.enforce_whitelist is not None:
        if not isinstance(tuning.enforce_whitelist, bool):
            raise ValueError("enforce-whitelist must be a boolean.")
        updates["enforce-whitelist"] = "true" if tuning.enforce_whitelist else "false"

    if tuning.enforce_secure_profile is not None:
        if not isinstance(tuning.enforce_secure_profile, bool):
            raise ValueError("enforce-secure-profile must be a boolean.")
        updates["enforce-secure-profile"] = (
            "true" if tuning.enforce_secure_profile else "false"
        )

    # Defensive guard: never allow non-allowlisted keys such as server-ip.
    disallowed = set(updates) - EDITABLE_PROPERTY_KEYS
    if disallowed:
        raise ValueError(f"Disallowed property edit attempted: {sorted(disallowed)}")

    return updates, warnings


def _update_properties_preserving_comments(
    original_text: str,
    updates: dict[str, str],
) -> tuple[str, tuple[ConfigDiffLine, ...]]:
    newline = "\r\n" if "\r\n" in original_text else "\n"
    raw_lines = original_text.splitlines(keepends=True)
    current_values: dict[str, str] = {}
    seen_keys: set[str] = set()
    out_lines: list[str] = []

    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw_line:
            out_lines.append(raw_line)
            continue

        line_ending = ""
        if raw_line.endswith("\r\n"):
            line_ending = "\r\n"
            body = raw_line[:-2]
        elif raw_line.endswith("\n"):
            line_ending = "\n"
            body = raw_line[:-1]
        else:
            body = raw_line

        key_part, val_part = body.split("=", 1)
        key = key_part.strip()
        if key in updates:
            current_values[key] = val_part.strip()
            seen_keys.add(key)
            out_lines.append(f"{key}={updates[key]}{line_ending}")
        else:
            out_lines.append(raw_line)

    missing_keys = [k for k in updates if k not in seen_keys]
    if missing_keys:
        if out_lines and not out_lines[-1].endswith(("\n", "\r\n")):
            out_lines[-1] += newline
        for key in missing_keys:
            out_lines.append(f"{key}={updates[key]}{newline}")

    diffs: list[ConfigDiffLine] = []
    for key, proposed in updates.items():
        current = current_values.get(key, "<unset>")
        if current != proposed:
            diffs.append(ConfigDiffLine(key=key, current=current, proposed=proposed))

    return "".join(out_lines), tuple(diffs)


def _format_diff_text(diffs: tuple[ConfigDiffLine, ...]) -> str:
    if not diffs:
        return "No changes."
    return "\n".join(f"- {d.key}: {d.current}  ->  {d.proposed}" for d in diffs)


def plan_server_properties_edit(
    server_dir: Path,
    tuning: SafeServerTuning,
    *,
    hardware_profile: str = "laptop_host_play",
) -> ConfigWritePlan:
    """Build a validated preview plan for safe server.properties tuning edits."""
    target = _validate_server_dir_and_target(server_dir, "server.properties")
    if not target.exists():
        raise ValueError("server.properties does not exist in the server directory.")

    updates, warnings = _tuning_to_updates(tuning, hardware_profile=hardware_profile)
    if not updates:
        return ConfigWritePlan(
            target_path=str(target),
            operation="update_server_properties",
            summary="No server.properties fields were requested.",
            warnings=tuple(warnings),
        )

    original = _safe_read_text(target)
    proposed_content, diffs = _update_properties_preserving_comments(original, updates)
    if diffs:
        warnings.append("Restart the Minecraft server for server.properties changes to take effect.")

    summary = (
        f"Update {len(diffs)} safe setting(s) in server.properties."
        if diffs
        else "server.properties already matches the requested values."
    )
    return ConfigWritePlan(
        target_path=str(target),
        operation="update_server_properties",
        summary=summary,
        diffs=diffs,
        warnings=tuple(warnings),
        requires_restart=bool(diffs),
        diff_text=_format_diff_text(diffs),
        proposed_content=proposed_content,
    )


def plan_laptop_host_play_preset(
    server_dir: Path,
    *,
    hardware_profile: str = "laptop_host_play",
) -> ConfigWritePlan:
    """Build a preview plan applying the recommended Laptop Host+Play preset (5-8 players)."""
    return plan_server_properties_edit(
        server_dir,
        LAPTOP_HOST_PLAY_PRESET,
        hardware_profile=hardware_profile,
    )


def _read_whitelist_list(target: Path) -> list[dict[str, object]]:
    if not target.exists():
        return []
    raw = _safe_read_text(target)
    if not raw.strip():
        return []
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"whitelist.json is malformed JSON: {exc}") from exc
    if not isinstance(parsed, list):
        raise ValueError("whitelist.json must contain a JSON array.")
    entries: list[dict[str, object]] = []
    for item in parsed:
        if not isinstance(item, dict):
            raise ValueError("whitelist.json contains a non-object entry.")
        entries.append(dict(item))
    return entries


def _validate_username(username: str) -> str:
    trimmed = (username or "").strip()
    if not _MC_USERNAME_RE.match(trimmed):
        raise ValueError(
            "Username must be 1-32 characters containing only letters, numbers, or underscores."
        )
    return trimmed


def _resolve_online_mode(server_dir: Path, online_mode: bool | None) -> bool | None:
    if online_mode is not None:
        return online_mode
    cfg = read_server_config(server_dir)
    if cfg.exists:
        return cfg.online_mode
    return None


def plan_whitelist_add(
    server_dir: Path,
    username: str,
    *,
    online_mode: bool | None = None,
    explicit_uuid: str | None = None,
) -> ConfigWritePlan:
    """Build a preview plan to add an exact-case username to whitelist.json."""
    target = _validate_server_dir_and_target(server_dir, "whitelist.json")
    exact_name = _validate_username(username)
    entries = _read_whitelist_list(target)
    warnings: list[str] = []

    resolved_online = _resolve_online_mode(server_dir, online_mode)
    if explicit_uuid is not None:
        try:
            entry_uuid = str(uuid.UUID(explicit_uuid.strip()))
        except ValueError as exc:
            raise ValueError("Provided UUID is not a valid UUID.") from exc
    elif resolved_online is False:
        entry_uuid = compute_offline_uuid(exact_name)
    elif resolved_online is True:
        raise ValueError(
            "Server is in online-mode=true; provide the verified Mojang UUID to add this player."
        )
    else:
        raise ValueError(
            "Unable to determine online-mode from server.properties; refusing to guess player UUID."
        )

    case_conflicts = [
        str(e.get("name", ""))
        for e in entries
        if str(e.get("name", "")).lower() == exact_name.lower()
        and str(e.get("name", "")) != exact_name
    ]
    if case_conflicts:
        warnings.append(
            f"Different casing already exists in whitelist.json ({', '.join(case_conflicts)}). "
            "Offline UUIDv3 values are case-sensitive; existing entries will NOT be merged or removed."
        )

    for existing in entries:
        if existing.get("name") == exact_name:
            if str(existing.get("uuid", "")).strip().lower() == entry_uuid.lower():
                return ConfigWritePlan(
                    target_path=str(target),
                    operation="whitelist_add",
                    summary=f"'{exact_name}' ({entry_uuid}) is already in whitelist.json.",
                    warnings=tuple(warnings),
                )
            warnings.append(
                f"'{exact_name}' already exists with UUID {existing.get('uuid')}; "
                "not overwriting existing entry automatically."
            )
            return ConfigWritePlan(
                target_path=str(target),
                operation="whitelist_add",
                summary=f"'{exact_name}' is already present with a different UUID.",
                warnings=tuple(warnings),
            )

    new_entries = [*entries, {"uuid": entry_uuid, "name": exact_name}]
    proposed_content = json.dumps(new_entries, indent=2) + "\n"
    diff = ConfigDiffLine(
        key="whitelist.json",
        current=f"{len(entries)} entry/entries",
        proposed=f"+ {exact_name} ({entry_uuid})",
    )
    if resolved_online is False:
        warnings.append(
            "Offline-mode UUIDv3 computed from exact username casing. "
            "Run /whitelist reload in-game or restart the server if it is currently running."
        )
    return ConfigWritePlan(
        target_path=str(target),
        operation="whitelist_add",
        summary=f"Add '{exact_name}' to whitelist.json.",
        diffs=(diff,),
        warnings=tuple(warnings),
        requires_restart=False,
        diff_text=_format_diff_text((diff,)),
        proposed_content=proposed_content,
    )


def plan_whitelist_remove(
    server_dir: Path,
    username: str,
) -> ConfigWritePlan:
    """Build a preview plan to remove only an exact-case username from whitelist.json."""
    target = _validate_server_dir_and_target(server_dir, "whitelist.json")
    exact_name = _validate_username(username)
    entries = _read_whitelist_list(target)
    warnings: list[str] = []

    kept = [e for e in entries if e.get("name") != exact_name]
    removed_count = len(entries) - len(kept)

    if removed_count == 0:
        case_conflicts = [
            str(e.get("name", ""))
            for e in entries
            if str(e.get("name", "")).lower() == exact_name.lower()
            and str(e.get("name", "")) != exact_name
        ]
        if case_conflicts:
            warnings.append(
                f"No exact match for '{exact_name}'. Different casing exists "
                f"({', '.join(case_conflicts)}) and was NOT removed."
            )
        return ConfigWritePlan(
            target_path=str(target),
            operation="whitelist_remove",
            summary=f"'{exact_name}' was not found in whitelist.json.",
            warnings=tuple(warnings),
        )

    proposed_content = json.dumps(kept, indent=2) + "\n"
    diff = ConfigDiffLine(
        key="whitelist.json",
        current=f"{len(entries)} entry/entries",
        proposed=f"- {exact_name} ({len(kept)} remaining)",
    )
    warnings.append(
        "Run /whitelist reload in-game or restart the server if it is currently running. "
        "If enforce-whitelist=false, already-connected players remain online until disconnected."
    )
    return ConfigWritePlan(
        target_path=str(target),
        operation="whitelist_remove",
        summary=f"Remove '{exact_name}' from whitelist.json.",
        diffs=(diff,),
        warnings=tuple(warnings),
        requires_restart=False,
        diff_text=_format_diff_text((diff,)),
        proposed_content=proposed_content,
    )


def apply_config_plan(
    server_dir: Path,
    plan: ConfigWritePlan,
    *,
    now_fn: Callable[[], datetime] | None = None,
) -> ConfigWriteResult:
    """Apply a validated ConfigWritePlan atomically with backup and post-write verification."""
    if not plan.has_changes:
        return ConfigWriteResult(
            success=True,
            target_path=plan.target_path,
            message="No changes needed.",
            verified=True,
            warnings=plan.warnings,
        )

    target_name = Path(plan.target_path).name
    try:
        target = _validate_server_dir_and_target(server_dir, target_name)
    except ValueError as exc:
        return ConfigWriteResult(
            success=False,
            target_path=plan.target_path,
            message=str(exc),
            verified=False,
            warnings=plan.warnings,
        )

    if target.resolve(strict=False) != Path(plan.target_path).resolve(strict=False):
        return ConfigWriteResult(
            success=False,
            target_path=str(target),
            message="Plan target path does not match the validated server directory path.",
            verified=False,
            warnings=plan.warnings,
        )

    clock_fn = now_fn or datetime.now
    backup_path = ""
    orig_mode = 0o644
    tmp_path: Path | None = None

    try:
        if target.exists():
            orig_st = os.lstat(target)
            orig_mode = orig_st.st_mode & 0o777
            orig_bytes = _safe_read_text(target).encode("utf-8")
            backup = _create_pre_change_backup(target, orig_bytes, orig_mode, clock_fn)
            backup_path = str(backup)

        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(plan.proposed_content)
            handle.flush()
            os.fsync(handle.fileno())

        os.chmod(tmp_path, orig_mode)
        os.replace(tmp_path, target)
        tmp_path = None

        verified_text = _safe_read_text(target)
        if verified_text != plan.proposed_content:
            return ConfigWriteResult(
                success=False,
                target_path=str(target),
                backup_path=backup_path,
                message="Post-write verification failed: file content mismatch.",
                verified=False,
                warnings=plan.warnings,
            )

        if target.name == "whitelist.json":
            parsed = json.loads(verified_text)
            if not isinstance(parsed, list):
                raise ValueError("Post-write whitelist.json verification failed.")

        msg = f"Updated {target.name} atomically and verified."
        if backup_path:
            msg += f" Backup saved to {Path(backup_path).name}."
        return ConfigWriteResult(
            success=True,
            target_path=str(target),
            backup_path=backup_path,
            message=msg,
            verified=True,
            warnings=plan.warnings,
        )
    except (OSError, ValueError, RuntimeError) as exc:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return ConfigWriteResult(
            success=False,
            target_path=str(target),
            backup_path=backup_path,
            message=f"Failed to write {target.name}: {exc}",
            verified=False,
            warnings=plan.warnings,
        )
