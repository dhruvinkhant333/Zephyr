"""End-to-end tests for ManagedServerRunner and MainWindow managed_process integration."""

from pathlib import Path
import stat
import sys
import textwrap

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from leoworld_control_center.core.managed_runner import ManagedServerRunner
from leoworld_control_center.core.profiles import ProfileManager
from leoworld_control_center.core.settings import SettingsManager
from leoworld_control_center.models.profile import ServerProfile
from leoworld_control_center.ui.components.profile_dialog import ImportServerDialog
from leoworld_control_center.ui.main_window import MainWindow


def _write_mock_java(path: Path, body: str) -> Path:
    script = f"#!{sys.executable}\n" + textwrap.dedent(body)
    path.write_text(script, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def _wait_until(predicate, timeout_ms: int = 5000) -> bool:
    app = QApplication.instance() or QApplication([])
    loop = QEventLoop()
    timer = QTimer()
    timer.setInterval(20)
    elapsed = [0]

    def tick():
        elapsed[0] += 20
        if predicate() or elapsed[0] >= timeout_ms:
            timer.stop()
            loop.quit()

    timer.timeout.connect(tick)
    timer.start()
    loop.exec()
    app.processEvents()
    return predicate()


def _make_server_dir(tmp_path: Path, *, eula: str = "eula=true\n") -> Path:
    srv = tmp_path / "managed-srv"
    srv.mkdir()
    (srv / "server.jar").write_bytes(b"fake-jar")
    (srv / "server.properties").write_text(
        "server-port=25585\nonline-mode=false\n", encoding="utf-8"
    )
    if eula is not None:
        (srv / "eula.txt").write_text(eula, encoding="utf-8")
    return srv


def test_managed_runner_refuses_missing_eula_without_modifying(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = _make_server_dir(tmp_path, eula="eula=false\n")
    mock_java = _write_mock_java(tmp_path / "java", "import sys\nsys.exit(0)\n")
    profile = ServerProfile(
        profile_id="m1",
        name="Managed One",
        server_dir=str(srv),
        runner_mode="managed_process",
        server_jar="server.jar",
        java_path=str(mock_java),
        cpu_nice=0,
    )
    runner = ManagedServerRunner()
    runner.set_profile(profile)
    errors = []
    runner.operation_finished.connect(lambda a, ok, msg: errors.append((a, ok, msg)))

    assert runner.control_server("start") is False
    assert errors and errors[0][1] is False
    assert "eula" in errors[0][2].lower()
    # Must NEVER silently rewrite eula.txt
    assert (srv / "eula.txt").read_text(encoding="utf-8") == "eula=false\n"


def test_managed_runner_rejects_symlink_jar_escape(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = _make_server_dir(tmp_path)
    outside = tmp_path / "outside.jar"
    outside.write_bytes(b"evil")
    (srv / "link.jar").symlink_to(outside)

    profile = ServerProfile(
        profile_id="m-sym",
        name="Sym",
        server_dir=str(srv),
        runner_mode="managed_process",
        server_jar="link.jar",
        cpu_nice=0,
    )
    runner = ManagedServerRunner()
    runner.set_profile(profile)
    results = []
    runner.operation_finished.connect(lambda a, ok, msg: results.append((ok, msg)))
    assert runner.control_server("start") is False
    assert results and results[0][0] is False


def test_managed_runner_lifecycle_redaction_whitelist_reload_and_graceful_stop(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = _make_server_dir(tmp_path)
    mock_java = _write_mock_java(
        tmp_path / "mock-java",
        """
        import sys
        if "-version" in sys.argv:
            print('openjdk version "25.0.1" 2025-10-21', file=sys.stderr)
            sys.exit(0)
        print("INFO: Player ran /login secret123", flush=True)
        print("INFO: READY", flush=True)
        for line in sys.stdin:
            cmd = line.strip()
            print(f"CMD:{cmd}", flush=True)
            if cmd == "stop":
                print("INFO: Stopping cleanly", flush=True)
                sys.exit(0)
        """,
    )
    profile = ServerProfile(
        profile_id="m-live",
        name="Live Managed",
        server_dir=str(srv),
        runner_mode="managed_process",
        server_jar="server.jar",
        java_path=str(mock_java),
        min_ram_mib=512,
        max_ram_mib=1024,
        jvm_preset="minimal",
        cpu_nice=0,
    )
    runner = ManagedServerRunner(graceful_timeout_ms=3000, terminate_timeout_ms=1000)
    runner.set_profile(profile)

    lines: list[str] = []
    runner.lines_received.connect(lines.extend)

    assert runner.control_server("start") is True
    assert _wait_until(lambda: any("READY" in ln for ln in lines))
    assert any("[redacted]" in ln and "secret123" not in ln for ln in lines)

    # Allowlisted whitelist reload command
    assert runner.send_whitelist_reload() is True
    assert _wait_until(lambda: any("CMD:whitelist reload" in ln for ln in lines))

    # Graceful stop
    assert runner.control_server("stop") is True
    assert _wait_until(lambda: not runner.is_running)
    assert runner.active_state == "inactive"
    assert any("CMD:stop" in ln for ln in lines)
    assert any("Stopping cleanly" in ln for ln in lines)
    runner.cleanup()


def test_managed_runner_crash_exit_sets_failed_and_cleanup_stops(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = _make_server_dir(tmp_path)
    crash_java = _write_mock_java(
        tmp_path / "crash-java",
        """
        import sys
        if "-version" in sys.argv:
            print('openjdk version "21.0.5" 2024-10-15', file=sys.stderr)
            sys.exit(0)
        print("FATAL: simulated crash", flush=True)
        sys.exit(2)
        """,
    )
    profile = ServerProfile(
        profile_id="m-crash",
        name="Crash Test",
        server_dir=str(srv),
        runner_mode="managed_process",
        server_jar="server.jar",
        java_path=str(crash_java),
        cpu_nice=0,
    )
    runner = ManagedServerRunner()
    runner.set_profile(profile)
    statuses = []
    runner.server_status_received.connect(statuses.append)

    assert runner.control_server("start") is True
    assert _wait_until(lambda: not runner.is_running and any(s.active_state == "failed" for s in statuses))
    assert runner.active_state == "failed"

    # Cleanup on an active dummy process stops it cleanly
    hang_java = _write_mock_java(
        tmp_path / "hang-java",
        """
        import sys, time
        if "-version" in sys.argv:
            print('openjdk version "21.0.5" 2024-10-15', file=sys.stderr)
            sys.exit(0)
        print("RUNNING", flush=True)
        for line in sys.stdin:
            if line.strip() == "stop":
                sys.exit(0)
        time.sleep(30)
        """,
    )
    runner.set_profile(ServerProfile.from_mapping({**profile.to_dict(), "java_path": str(hang_java)}))
    lines: list[str] = []
    runner.lines_received.connect(lines.extend)
    assert runner.control_server("start") is True
    assert _wait_until(lambda: any("RUNNING" in ln for ln in lines))
    runner.cleanup()
    assert runner.is_running is False


def test_main_window_managed_process_console_and_guards(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    srv = _make_server_dir(tmp_path)
    mock_java = _write_mock_java(
        tmp_path / "mw-java",
        """
        import sys
        if "-version" in sys.argv:
            print('openjdk version "25.0.1" 2025-10-21', file=sys.stderr)
            sys.exit(0)
        print("INFO: Started /login hunter2", flush=True)
        for line in sys.stdin:
            if line.strip() == "stop":
                sys.exit(0)
        """,
    )
    prof = ServerProfile(
        profile_id="mw-managed",
        name="My Managed SMP",
        server_dir=str(srv),
        runner_mode="managed_process",
        server_jar="server.jar",
        java_path=str(mock_java),
        cpu_nice=0,
    )
    pm = ProfileManager(profiles_path=tmp_path / "profiles.json")
    pm.add_profile(prof, set_active=True, persist=False)
    pm.save()

    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, profile_manager=pm, auto_start=False)

    # Start/Stop enabled for managed_process, runtime card visible, console switched
    assert window.overview_page.start_button.isEnabled() is True
    assert window.settings_page.runtime_card.isHidden() is False
    assert "Managed Process Output" in window.console_page.header.subtitle_label.text()

    # Launch managed server and verify redacted output flows into ConsolePage
    assert window.managed_runner.control_server("start") is True
    assert _wait_until(
        lambda: any("Started" in ln for ln in window.console_page.buffered_lines)
    )
    assert all("hunter2" not in ln for ln in window.console_page.buffered_lines)
    assert any("[redacted]" in ln for ln in window.console_page.buffered_lines)

    # Profile switch is blocked while managed server is running
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    window._on_profile_selected(pm.profiles[0].profile_id)
    assert window._active_profile.profile_id == "mw-managed"
    assert warned

    # Close event prompts and stops cleanly when user approves
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    window.close()
    assert window.managed_runner.is_running is False


def test_import_server_dialog_populates_managed_jar_and_jvm_options(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = _make_server_dir(tmp_path)
    (srv / "fabric-server-launch.jar").write_bytes(b"jar")

    dlg = ImportServerDialog()
    dlg.dir_edit.setText(str(srv))
    dlg.inspect_current_dir()
    assert dlg.jar_combo.currentText() == "fabric-server-launch.jar"
    assert "Direct managed Java" in dlg.mode_note_label.text()

    dlg.ram_cap_combo.setCurrentIndex(3)  # 6 GiB
    dlg.jvm_preset_combo.setCurrentIndex(1)  # aikar_g1gc
    prof = dlg.build_profile()
    assert prof.runner_mode == "managed_process"
    assert prof.server_jar == "fabric-server-launch.jar"
    assert prof.max_ram_mib == 6144
    assert prof.jvm_preset == "aikar_g1gc"
