"""Read-only, bounded, redacted crash log explainer for Minecraft servers."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat

from leoworld_control_center.core.process import redact_sensitive_text
from leoworld_control_center.models.crash import CrashAnalysis

MAX_CRASH_READ_BYTES = 256 * 1024
MAX_EXCERPT_CHARS = 1200


@dataclass(frozen=True)
class _CrashRule:
    code: str
    severity: str
    title: str
    plain_summary: str
    recommended_actions: tuple[str, ...]
    patterns: tuple[re.Pattern[str], ...]


_CRASH_RULES: tuple[_CrashRule, ...] = (
    _CrashRule(
        code="java_version_mismatch",
        severity="error",
        title="Java Version Mismatch",
        plain_summary=(
            "The server or one of its mods was built for a newer Java version than the one used to launch it."
        ),
        recommended_actions=(
            "Open Settings and select a newer Java runtime (for example, Java 21+ or Java 25 for MC 26.x).",
            "Confirm your server JAR and mods match the installed Minecraft version.",
            "Try starting the server again after saving runtime settings.",
        ),
        patterns=(
            re.compile(r"UnsupportedClassVersionError", re.IGNORECASE),
            re.compile(r"compiled by a more recent version of the Java Runtime", re.IGNORECASE),
            re.compile(r"requires Java\b", re.IGNORECASE),
        ),
    ),
    _CrashRule(
        code="port_in_use",
        severity="error",
        title="Server Port Already in Use",
        plain_summary=(
            "Another program or an earlier server instance is already listening on the Minecraft port."
        ),
        recommended_actions=(
            "Check if another Minecraft server instance is already running and stop it cleanly.",
            "Wait a few seconds for the previous shutdown to release the port.",
            "If you host multiple servers, assign a different port in server.properties and profile settings.",
        ),
        patterns=(
            re.compile(r"FAILED TO BIND TO PORT", re.IGNORECASE),
            re.compile(r"Address already in use", re.IGNORECASE),
        ),
    ),
    _CrashRule(
        code="out_of_memory",
        severity="error",
        title="Out of Memory",
        plain_summary=(
            "The server ran out of allocated RAM (Java heap memory) and crashed or froze."
        ),
        recommended_actions=(
            "Increase the server maximum RAM slightly in Settings if your host has enough free memory.",
            "Close heavy background apps or browsers while hosting and playing together.",
            "Lower view-distance/simulation-distance or remove heavy mods/chunks if memory remains tight.",
        ),
        patterns=(
            re.compile(r"java\.lang\.OutOfMemoryError", re.IGNORECASE),
        ),
    ),
    _CrashRule(
        code="eula_not_accepted",
        severity="warning",
        title="Minecraft EULA Not Accepted",
        plain_summary=(
            "The server refused to start because the Minecraft EULA has not been accepted yet in eula.txt."
        ),
        recommended_actions=(
            "Review the Minecraft EULA at https://aka.ms/MinecraftEULA.",
            "Open eula.txt in your server folder and change eula=false to eula=true.",
            "Save the file and start the server again.",
        ),
        patterns=(
            re.compile(r"You need to agree to the EULA", re.IGNORECASE),
        ),
    ),
    _CrashRule(
        code="mod_dependency_error",
        severity="error",
        title="Mod or Plugin Dependency Error",
        plain_summary=(
            "One or more mods or plugins are incompatible, missing a required dependency, or failed to load."
        ),
        recommended_actions=(
            "Read the technical details below to spot the mod or dependency name.",
            "Install the missing dependency or update/remove the incompatible mod or plugin.",
            "Verify all installed mods match your exact Minecraft version and loader (Fabric/Paper/etc.).",
        ),
        patterns=(
            re.compile(r"Mod resolution failed", re.IGNORECASE),
            re.compile(r"Incompatible mods found", re.IGNORECASE),
            re.compile(r"Missing or unsupported mandatory dependencies", re.IGNORECASE),
            re.compile(r"Could not load 'plugins/", re.IGNORECASE),
        ),
    ),
    _CrashRule(
        code="world_lock_or_corrupt",
        severity="error",
        title="World Locked or Corrupted",
        plain_summary=(
            "The server could not safely open the world directory because it is locked by another process or appears damaged."
        ),
        recommended_actions=(
            "Stop any duplicate server process that might still be holding session.lock.",
            "Do NOT delete world files manually — take a backup copy first if possible.",
            "If level.dat is damaged, use Backups → Restore Selected... to restore a verified snapshot safely.",
        ),
        patterns=(
            re.compile(r"Failed to check session lock", re.IGNORECASE),
            re.compile(r"\bsession\.lock\b", re.IGNORECASE),
            re.compile(r"Exception reading level\.dat", re.IGNORECASE),
            re.compile(r"\bCorrupt\b", re.IGNORECASE),
        ),
    ),
)

_FALLBACK_ERROR_PATTERN = re.compile(r"\b(?:ERROR|FATAL)\b|Crash Report", re.IGNORECASE)


def _is_within_root(resolved_root: Path, resolved_target: Path) -> bool:
    try:
        resolved_target.relative_to(resolved_root)
        return True
    except ValueError:
        return False


def _read_bounded_contained_text(
    server_root: Path,
    candidate: Path,
    *,
    from_tail: bool,
    max_bytes: int = MAX_CRASH_READ_BYTES,
) -> tuple[str | None, bool]:
    """Safely read up to `max_bytes` from a non-symlink regular file strictly inside `server_root`.

    Returns (decoded_text_or_none, skipped_unsafe_symlink).
    """
    try:
        resolved_root = server_root.resolve(strict=True)
    except OSError:
        return None, False

    try:
        rel = candidate.relative_to(server_root)
    except ValueError:
        return None, True

    cursor = server_root
    for part in rel.parts:
        cursor = cursor / part
        try:
            st = cursor.lstat()
        except FileNotFoundError:
            return None, False
        except OSError:
            return None, False
        if stat.S_ISLNK(st.st_mode):
            return None, True

    try:
        resolved_file = candidate.resolve(strict=True)
    except OSError:
        return None, False

    if resolved_file == resolved_root or not _is_within_root(resolved_root, resolved_file):
        return None, True

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(resolved_file, open_flags)
    except OSError:
        return None, False

    try:
        try:
            fst = os.fstat(fd)
        except OSError:
            return None, False
        if not stat.S_ISREG(fst.st_mode):
            return None, False

        if from_tail and fst.st_size > max_bytes:
            try:
                os.lseek(fd, fst.st_size - max_bytes, os.SEEK_SET)
            except OSError:
                return None, False

        chunks: list[bytes] = []
        remaining = max_bytes
        while remaining > 0:
            try:
                chunk = os.read(fd, min(65536, remaining))
            except OSError:
                return None, False
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)

    return b"".join(chunks).decode("utf-8", errors="replace"), False


def _find_newest_crash_report(server_root: Path) -> tuple[Path | None, bool]:
    """Return the newest non-symlink .txt file directly inside server_dir/crash-reports/."""
    crash_dir = server_root / "crash-reports"
    try:
        dir_st = crash_dir.lstat()
    except FileNotFoundError:
        return None, False
    except OSError:
        return None, False

    if stat.S_ISLNK(dir_st.st_mode):
        return None, True
    if not stat.S_ISDIR(dir_st.st_mode):
        return None, False

    try:
        resolved_root = server_root.resolve(strict=True)
        resolved_crash_dir = crash_dir.resolve(strict=True)
    except OSError:
        return None, False

    if not _is_within_root(resolved_root, resolved_crash_dir):
        return None, True

    newest_path: Path | None = None
    newest_mtime = -1.0
    saw_unsafe_symlink = False

    try:
        with os.scandir(resolved_crash_dir) as entries:
            for entry in entries:
                if not entry.name.lower().endswith(".txt"):
                    continue
                entry_path = crash_dir / entry.name
                try:
                    lst = entry_path.lstat()
                except OSError:
                    continue
                if stat.S_ISLNK(lst.st_mode):
                    saw_unsafe_symlink = True
                    continue
                if not stat.S_ISREG(lst.st_mode):
                    continue
                if lst.st_mtime >= newest_mtime:
                    newest_mtime = lst.st_mtime
                    newest_path = entry_path
    except OSError:
        return None, saw_unsafe_symlink

    return newest_path, saw_unsafe_symlink


def _extract_redacted_excerpt(
    text: str,
    match_start: int,
    *,
    context_lines: int = 2,
) -> str:
    """Return bounded, redacted log lines surrounding `match_start`."""
    lines = text.splitlines()
    if not lines:
        return ""

    # Determine which line contains match_start.
    cursor = 0
    line_idx = 0
    for idx, line in enumerate(lines):
        next_cursor = cursor + len(line) + 1
        if match_start < next_cursor:
            line_idx = idx
            break
        cursor = next_cursor
    else:
        line_idx = len(lines) - 1

    start_idx = max(0, line_idx - context_lines)
    end_idx = min(len(lines), line_idx + context_lines + 1)
    snippet = "\n".join(lines[start_idx:end_idx]).strip()
    return redact_sensitive_text(
        snippet,
        include_auth_filenames=True,
        max_length=MAX_EXCERPT_CHARS,
    )


def analyze_server_crash(server_dir: Path | str) -> CrashAnalysis:
    """Inspect only `logs/latest.log` and newest `crash-reports/*.txt` read-only."""
    server_root = Path(server_dir)
    try:
        root_st = os.lstat(server_root)
    except FileNotFoundError:
        return CrashAnalysis(
            code="no_crash_detected",
            severity="info",
            title="No Crash Detected",
            plain_summary="Server folder does not exist yet, so no logs are available to inspect.",
            recommended_actions=(
                "Start the server once to generate logs, or verify the profile server folder path.",
            ),
            found_issue=False,
        )
    except OSError as exc:
        return CrashAnalysis(
            code="no_crash_detected",
            severity="info",
            title="No Crash Detected",
            plain_summary=f"Unable to inspect server folder: {exc}",
            recommended_actions=("Verify permissions for the configured server directory.",),
            found_issue=False,
        )

    if stat.S_ISLNK(root_st.st_mode) or not stat.S_ISDIR(root_st.st_mode):
        return CrashAnalysis(
            code="no_crash_detected",
            severity="warning",
            title="Unsafe Server Directory",
            plain_summary="Refused to scan server logs because the server directory is a symlink or not a folder.",
            recommended_actions=("Point this profile to a real local server directory.",),
            found_issue=False,
        )

    sources: list[tuple[str, str]] = []
    skipped_symlink = False

    newest_report, report_unsafe = _find_newest_crash_report(server_root)
    if report_unsafe:
        skipped_symlink = True
    if newest_report is not None:
        report_text, unsafe = _read_bounded_contained_text(
            server_root, newest_report, from_tail=False
        )
        if unsafe:
            skipped_symlink = True
        elif report_text:
            sources.append((str(newest_report), report_text))

    latest_log = server_root / "logs" / "latest.log"
    log_text, log_unsafe = _read_bounded_contained_text(
        server_root, latest_log, from_tail=True
    )
    if log_unsafe:
        skipped_symlink = True
    elif log_text:
        sources.append((str(latest_log), log_text))

    if not sources:
        summary = (
            "No crash reports or log files were inspected safely (an unsafe symlink was skipped)."
            if skipped_symlink
            else "No crash reports or logs/latest.log were found in this server folder yet."
        )
        return CrashAnalysis(
            code="no_crash_detected",
            severity="info",
            title="No Crash Detected",
            plain_summary=summary,
            recommended_actions=(
                "If the server failed to launch before creating logs, check the Live Console output.",
            ),
            found_issue=False,
        )

    # Check known crash signatures in strict priority order.
    for rule in _CRASH_RULES:
        for source_path, text in sources:
            for pattern in rule.patterns:
                match = pattern.search(text)
                if match is not None:
                    excerpt = _extract_redacted_excerpt(text, match.start())
                    return CrashAnalysis(
                        code=rule.code,
                        severity=rule.severity,
                        title=rule.title,
                        plain_summary=rule.plain_summary,
                        recommended_actions=rule.recommended_actions,
                        source_file=source_path,
                        matched_excerpt=excerpt,
                        found_issue=True,
                    )

    # Fallback: generic error/fatal/crash report marker without a known rule match.
    for source_path, text in sources:
        match = _FALLBACK_ERROR_PATTERN.search(text)
        if match is not None:
            excerpt = _extract_redacted_excerpt(text, match.start())
            return CrashAnalysis(
                code="unknown_crash",
                severity="warning",
                title="Unrecognized Error in Server Logs",
                plain_summary=(
                    "An error or crash report marker was found, but it does not match a known quick-fix pattern."
                ),
                recommended_actions=(
                    "Open Live Console to inspect the surrounding log lines (secrets are redacted automatically).",
                    "Review recent mod, plugin, or config changes made before the failure.",
                    "If the world will not load, consider restoring a verified backup snapshot safely.",
                ),
                source_file=source_path,
                matched_excerpt=excerpt,
                found_issue=True,
            )

    return CrashAnalysis(
        code="no_crash_detected",
        severity="info",
        title="No Crash Detected",
        plain_summary="No error markers or known crash patterns were found in the inspected server logs.",
        recommended_actions=(
            "If something still looks wrong, check the Live Console for recent activity.",
        ),
        source_file=sources[0][0],
        found_issue=False,
    )
