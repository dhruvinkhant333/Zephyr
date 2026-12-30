"""Tests for read-only crash explainer, allowlisted stdin quick actions, and dual-mode UI."""

import os
from pathlib import Path
import sys

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
import pytest

from leoworld_control_center.core.crash_explainer import (
    MAX_CRASH_READ_BYTES,
    analyze_server_crash,
)
from leoworld_control_center.core.managed_runner import ManagedServerRunner
from leoworld_control_center.models.crash import CrashAnalysis
from leoworld_control_center.models.profile import ServerProfile
from leoworld_control_center.models.server_status import ServerReadiness
from leoworld_control_center.ui.components.crash_dialog import CrashExplainerDialog
from leoworld_control_center.ui.pages.console_page import ConsolePage
from leoworld_control_center.ui.pages.overview_page import OverviewPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_latest_log(server_dir: Path, text: str) -> Path:
    logs_dir = server_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "latest.log"
    log_path.write_text(text, encoding="utf-8")
    return log_path


@pytest.mark.parametrize(
    ("log_text", "expected_code"),
    [
        (
            "[10:00:00] [main/ERROR]: java.lang.UnsupportedClassVersionError: class file version 69.0\n",
            "java_version_mismatch",
        ),
        (
            "[10:00:00] [main/WARN]: **** FAILED TO BIND TO PORT!\nAddress already in use\n",
            "port_in_use",
        ),
        (
            "[10:00:00] [Server thread/ERROR]: java.lang.OutOfMemoryError: Java heap space\n",
            "out_of_memory",
        ),
        (
            "[10:00:00] [main/INFO]: You need to agree to the EULA in order to run the server.\n",
            "eula_not_accepted",
        ),
        (
            "[10:00:00] [main/ERROR]: Incompatible mods found! Missing or unsupported mandatory dependencies.\n",
            "mod_dependency_error",
        ),
        (
            "[10:00:00] [Server thread/ERROR]: Failed to check session lock for world\n",
            "world_lock_or_corrupt",
        ),
    ],
)
def test_analyze_known_crash_rules(tmp_path: Path, log_text: str, expected_code: str):
    server_dir = tmp_path / "server"
    log_path = _write_latest_log(server_dir, log_text)

    analysis = analyze_server_crash(server_dir)
    assert analysis.found_issue is True
    assert analysis.code == expected_code
    assert analysis.source_file == str(log_path)
    assert analysis.recommended_actions


def test_crash_report_priority_and_newest_selection(tmp_path: Path):
    server_dir = tmp_path / "server"
    crash_dir = server_dir / "crash-reports"
    crash_dir.mkdir(parents=True)

    old_report = crash_dir / "crash-old.txt"
    old_report.write_text("---- Minecraft Crash Report ----\njava.lang.OutOfMemoryError\n", encoding="utf-8")
    os.utime(old_report, (1700000000, 1700000000))

    new_report = crash_dir / "crash-new.txt"
    new_report.write_text(
        "---- Minecraft Crash Report ----\nException reading level.dat\n",
        encoding="utf-8",
    )
    os.utime(new_report, (1700001000, 1700001000))

    _write_latest_log(server_dir, "[10:00:00] [main/INFO]: Server started normally.\n")

    analysis = analyze_server_crash(server_dir)
    assert analysis.found_issue is True
    assert analysis.code == "world_lock_or_corrupt"
    assert analysis.source_file == str(new_report)


def test_unknown_crash_and_no_crash_detected(tmp_path: Path):
    missing = tmp_path / "does_not_exist"
    res_missing = analyze_server_crash(missing)
    assert res_missing.found_issue is False
    assert res_missing.code == "no_crash_detected"

    clean_server = tmp_path / "clean"
    _write_latest_log(clean_server, "[10:00:00] [Server thread/INFO]: Done (1.2s)!\n")
    res_clean = analyze_server_crash(clean_server)
    assert res_clean.found_issue is False
    assert res_clean.code == "no_crash_detected"

    unknown_server = tmp_path / "unknown"
    _write_latest_log(
        unknown_server,
        "[10:00:00] [Server thread/FATAL]: Something completely unexpected exploded\n",
    )
    res_unknown = analyze_server_crash(unknown_server)
    assert res_unknown.found_issue is True
    assert res_unknown.code == "unknown_crash"
    assert res_unknown.severity == "warning"


def test_symlink_escape_refused_and_tail_bounded(tmp_path: Path):
    server_dir = tmp_path / "server"
    logs_dir = server_dir / "logs"
    logs_dir.mkdir(parents=True)

    secret_file = tmp_path / "outside_secret.log"
    secret_file.write_text(
        "java.lang.OutOfMemoryError\n/login topsecret123\n", encoding="utf-8"
    )
    (logs_dir / "latest.log").symlink_to(secret_file)

    crash_outside = tmp_path / "outside_crashes"
    crash_outside.mkdir()
    (crash_outside / "crash-1.txt").write_text("Address already in use\n", encoding="utf-8")
    (server_dir / "crash-reports").symlink_to(crash_outside)

    analysis = analyze_server_crash(server_dir)
    assert analysis.found_issue is False
    assert analysis.code == "no_crash_detected"
    assert "topsecret123" not in analysis.matched_excerpt
    assert "symlink" in analysis.plain_summary.lower()

    # Verify bounded tail reading picks up error at the end of a >256 KiB log file.
    big_server = tmp_path / "big_server"
    padding = ("x" * 100 + "\n") * ((MAX_CRASH_READ_BYTES // 101) + 500)
    _write_latest_log(
        big_server,
        padding + "[12:00:00] [main/ERROR]: java.lang.OutOfMemoryError: heap\n",
    )
    big_analysis = analyze_server_crash(big_server)
    assert big_analysis.found_issue is True
    assert big_analysis.code == "out_of_memory"


def test_secret_redaction_in_matched_excerpt(tmp_path: Path):
    server_dir = tmp_path / "server"
    _write_latest_log(
        server_dir,
        "\n".join([
            "[10:00:00] [Server thread/INFO]: Player issued /login mysecret123",
            "[10:00:01] [Server thread/INFO]: Loaded offline-utils-auth.json",
            "[10:00:02] [Server thread/ERROR]: java.lang.OutOfMemoryError: Java heap space",
            "[10:00:03] [Server thread/INFO]: token=tskey-supersecret999",
        ]) + "\n",
    )
    analysis = analyze_server_crash(server_dir)
    assert analysis.found_issue is True
    assert analysis.code == "out_of_memory"
    assert "mysecret123" not in analysis.matched_excerpt
    assert "tskey-supersecret999" not in analysis.matched_excerpt
    assert "offline-utils-auth.json" not in analysis.matched_excerpt
    assert "[redacted]" in analysis.matched_excerpt


def test_managed_runner_allowlisted_quick_actions(qapp, tmp_path: Path):
    server_dir = tmp_path / "managed_server"
    server_dir.mkdir()
    (server_dir / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    (server_dir / "server.jar").write_bytes(b"fake-jar")

    script = tmp_path / "fake_mc.py"
    script.write_text(
        "import sys\n"
        "print('SERVER_READY', flush=True)\n"
        "for line in sys.stdin:\n"
        "    cmd = line.strip()\n"
        "    print(f'ECHO:{cmd}', flush=True)\n"
        "    if cmd == 'stop':\n"
        "        break\n",
        encoding="utf-8",
    )

    profile = ServerProfile(
        profile_id="test-quick",
        name="Test Quick",
        minecraft_version="1.21.4",
        server_dir=str(server_dir),
        runner_mode="managed_process",
        server_jar="server.jar",
        java_path=sys.executable,
        cpu_nice=0,
    )

    runner = ManagedServerRunner(graceful_timeout_ms=2000, terminate_timeout_ms=1000)
    assert runner.set_profile(profile) is True

    # Inactive runner must refuse allowlisted commands.
    assert runner.send_save_all() is False
    assert runner.send_list_players() is False

    # Override command builder to run synthetic Python echo script instead of JVM.
    from leoworld_control_center.models.runtime import JavaRuntimeInfo

    runner._validate_launch = lambda _p: (  # type: ignore[method-assign]
        True,
        "",
        server_dir,
        Path("server.jar"),
        JavaRuntimeInfo(path=sys.executable, major_version=21, source="test"),
    )
    runner._build_command = lambda _p, _j, _r: (sys.executable, ["-u", str(script)])  # type: ignore[method-assign]

    lines: list[str] = []
    loop = QEventLoop()

    def _on_lines(batch: list[str]) -> None:
        lines.extend(batch)
        if any("ECHO:save-all" in x for x in lines) and any("ECHO:list" in x for x in lines):
            loop.quit()

    runner.lines_received.connect(_on_lines)
    assert runner.control_server("start") is True

    QTimer.singleShot(
        150,
        lambda: (runner.send_save_all(), runner.send_list_players()),
    )
    QTimer.singleShot(5000, loop.quit)
    loop.exec()

    runner.cleanup()
    assert any("ECHO:save-all" in x for x in lines)
    assert any("ECHO:list" in x for x in lines)


def test_crash_dialog_simple_and_advanced_modes(qapp):
    analysis = CrashAnalysis(
        code="port_in_use",
        severity="error",
        title="Server Port Already in Use",
        plain_summary="Port 25565 is already taken.",
        recommended_actions=("Stop the other server.", "Retry starting."),
        source_file="/tmp/fake/logs/latest.log",
        matched_excerpt="FAILED TO BIND TO PORT\n[redacted]",
        found_issue=True,
    )

    simple_dlg = CrashExplainerDialog(analysis, advanced_mode=False)
    assert simple_dlg.details_card.isHidden() is True
    assert "1. Stop the other server." in simple_dlg.fixes_label.text()
    simple_dlg.details_toggle.setChecked(True)
    assert simple_dlg.details_card.isHidden() is False
    assert "[redacted]" in simple_dlg.excerpt_edit.toPlainText()

    adv_dlg = CrashExplainerDialog(analysis, advanced_mode=True)
    assert adv_dlg.details_card.isHidden() is False
    assert "/tmp/fake/logs/latest.log" in adv_dlg.details_kv._values["source"].text()


def test_overview_and_console_quick_action_gating(qapp):
    overview = OverviewPage()
    # Simple Mode, unknown -> Diagnose & Save World hidden
    assert overview.diagnose_button.isHidden() is True
    assert overview.save_world_button.isHidden() is True

    # Failed status reveals Diagnose Issue even in Simple Mode
    overview.update_readiness(ServerReadiness.FAILED)
    assert overview.diagnose_button.isHidden() is False

    # Advanced Mode keeps Diagnose Issue accessible when stopped/active
    overview.update_readiness(ServerReadiness.READY_FOR_PLAYERS)
    assert overview.diagnose_button.isHidden() is True
    overview.set_advanced_mode(True)
    assert overview.diagnose_button.isHidden() is False

    # Save World only visible/enabled when managed_process and running
    overview.set_managed_quick_actions(is_managed=False, running=True)
    assert overview.save_world_button.isHidden() is True
    assert overview.save_world_button.isEnabled() is False

    overview.set_managed_quick_actions(is_managed=True, running=False)
    assert overview.save_world_button.isHidden() is True
    assert overview.save_world_button.isEnabled() is False

    overview.set_managed_quick_actions(is_managed=True, running=True)
    assert overview.save_world_button.isHidden() is False
    assert overview.save_world_button.isEnabled() is True

    console = ConsolePage()
    # Default systemd_user mode: live quick actions disabled, Diagnose Issue enabled
    assert console.save_world_button.isEnabled() is False
    assert console.reload_whitelist_button.isEnabled() is False
    assert console.list_players_button.isEnabled() is False
    assert console.diagnose_issue_button.isEnabled() is True

    # Managed mode while stopped: still disabled
    console.set_source_mode(True, "My Server")
    console.set_server_active(False)
    assert console.save_world_button.isEnabled() is False
    assert console.reload_whitelist_button.isEnabled() is False
    assert console.list_players_button.isEnabled() is False

    # Managed mode while running: all enabled
    console.set_server_active(True)
    assert console.save_world_button.isEnabled() is True
    assert console.reload_whitelist_button.isEnabled() is True
    assert console.list_players_button.isEnabled() is True
    assert console.diagnose_issue_button.isEnabled() is True

    # Switching back to systemd_user mode disables live quick actions immediately
    console.set_source_mode(False, "leoworld-26.4.service")
    assert console.save_world_button.isEnabled() is False
    assert console.reload_whitelist_button.isEnabled() is False
    assert console.list_players_button.isEnabled() is False
    assert console.diagnose_issue_button.isEnabled() is True
