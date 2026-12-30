"""End-to-end tests for ManagedServerRunner and MainWindow managed_process integration."""

from pathlib import Path
import stat
import sys
import textwrap
import time

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from zephyr.core.managed_runner import ManagedServerRunner
from zephyr.core.profiles import ProfileManager
from zephyr.core.server_diagnostics import ServerDiagnosticsService, read_proc_metrics
from zephyr.core.settings import SettingsManager
from zephyr.models.profile import ServerProfile
from zephyr.models.server_status import ServerProcessHealth, ServerStatus
from zephyr.models.settings import AppSettings
from zephyr.ui.components.profile_dialog import ImportServerDialog
from zephyr.ui.main_window import MainWindow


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


def test_server_status_defensive_coercion_handles_int_and_none():
    st = ServerStatus(
        main_pid=98469,  # type: ignore[arg-type]
        exec_main_status=0,  # type: ignore[arg-type]
        exec_main_code=None,  # type: ignore[arg-type]
        result=None,  # type: ignore[arg-type]
        active_enter_timestamp=None,  # type: ignore[arg-type]
        inactive_enter_timestamp=None,  # type: ignore[arg-type]
    )
    assert st.main_pid == "98469"
    assert isinstance(st.display_pid, str)
    assert st.display_pid == "98469"
    assert st.numeric_pid == 98469
    assert st.exec_main_status == "0"
    assert st.exec_main_code == ""
    assert st.result == ""
    assert st.display_started == "—"

    st_none = ServerStatus(main_pid=None)  # type: ignore[arg-type]
    assert st_none.main_pid == "0"
    assert st_none.display_pid == "—"
    assert st_none.numeric_pid is None


def test_read_proc_metrics_and_diagnostics_abort_on_stop(tmp_path):
    _app = QApplication.instance() or QApplication([])
    import os

    metrics = read_proc_metrics(os.getpid())
    assert metrics["pid"] == os.getpid()
    assert isinstance(metrics["rss_bytes"], int) and metrics["rss_bytes"] > 0
    assert isinstance(metrics["threads"], int) and metrics["threads"] >= 1
    assert isinstance(metrics["cpu_usage_nsec"], int) and metrics["cpu_usage_nsec"] >= 0
    assert metrics["uptime_seconds"] is None or metrics["uptime_seconds"] >= 0

    assert read_proc_metrics(-1) == {}
    assert read_proc_metrics(0) == {}

    # Stopping while a diagnostics refresh is in flight immediately emits inactive health
    svc = ServerDiagnosticsService()
    emitted: list[ServerProcessHealth] = []
    svc.diagnostics_received.connect(emitted.append)
    assert svc.refresh(main_pid=os.getpid(), is_active=True, port=25599, enable_status=False) is True
    assert svc.refresh(main_pid=None, is_active=False, port=25599, enable_status=False) is True
    assert emitted and emitted[-1].pid is None and emitted[-1].slp_available is False
    svc.cleanup()
    _app.processEvents()


def test_main_window_managed_process_full_lifecycle_sync(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    srv = _make_server_dir(tmp_path)
    (srv / "server.properties").write_text(
        "server-port=25587\nonline-mode=false\nenable-status=false\n", encoding="utf-8"
    )
    mock_java = _write_mock_java(
        tmp_path / "full-java",
        """
        import sys, time
        if "-version" in sys.argv:
            print('openjdk version "25.0.1" 2025-10-21', file=sys.stderr)
            sys.exit(0)
        print("INFO: Done (0.123s)! For help, type \\"help\\"", flush=True)
        for line in sys.stdin:
            cmd = line.strip()
            print(f"ECHO:{cmd}", flush=True)
            if cmd == "stop":
                print("INFO: Server stopped cleanly.", flush=True)
                sys.exit(0)
        time.sleep(30)
        """,
    )
    prof = ServerProfile(
        profile_id="mw-full",
        name="Full Lifecycle SMP",
        server_dir=str(srv),
        runner_mode="managed_process",
        server_jar="server.jar",
        java_path=str(mock_java),
        port=25587,
        max_ram_mib=4096,
        min_ram_mib=1024,
        cpu_nice=0,
    )
    pm = ProfileManager(profiles_path=tmp_path / "profiles.json")
    pm.add_profile(prof, set_active=True, persist=False)
    pm.save()
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")

    slot_errors: list[BaseException] = []
    old_hook = sys.excepthook

    def capture_hook(exc_type, exc_value, exc_tb):
        slot_errors.append(exc_value)

    sys.excepthook = capture_hook
    window = MainWindow(settings_manager=settings_mgr, profile_manager=pm, auto_start=False)
    try:
        # 1. Initial stopped state
        window.refresh()
        assert window.overview_page.start_button.isEnabled() is True
        assert window.overview_page.stop_button.isEnabled() is False
        assert window.overview_page.restart_button.isEnabled() is False
        assert window.server_page.start_button.isEnabled() is True
        assert window.server_page.stop_button.isEnabled() is False
        assert window.server_page.restart_button.isEnabled() is False
        assert window.console_page.save_world_button.isEnabled() is False
        assert window.console_page.reload_whitelist_button.isEnabled() is False
        assert window.console_page.list_players_button.isEnabled() is False
        assert window.console_page.stream_badge.text() == "Stopped"

        # 2. Start -> activating/starting -> active/running
        seen_states: list[str] = []
        window.managed_runner.server_status_received.connect(
            lambda s: seen_states.append(s.active_state)
        )
        assert window.managed_runner.control_server("start") is True
        assert "activating" in seen_states
        # Double-start must be blocked while activating/active
        assert window.overview_page.start_button.isEnabled() is False
        assert window.managed_runner.control_server("start") is False

        assert _wait_until(
            lambda: (
                window.managed_runner.active_state == "active"
                and any("Done (" in ln for ln in window.console_page.buffered_lines)
            )
        )
        # Wait briefly so a second refresh has > MIN_CPU_SAMPLE_INTERVAL_SEC for interval CPU %
        time.sleep(0.35)
        window.refresh()
        assert _wait_until(
            lambda: window._last_health is not None and window._last_health.rss_bytes is not None,
            timeout_ms=5000,
        )

        # 3. Verify FULL sync across Overview, Server, Console, Performance, Restore, status bar
        real_pid = str(window.managed_runner._last_pid)
        assert real_pid.isdigit() and int(real_pid) > 0
        assert window.statusBar().currentMessage() == "System information updated."
        assert window.overview_page.server_kv._values["pid"].text() == real_pid
        assert window.server_page.details_kv._values["pid"].text() == real_pid
        assert "ACTIVE" in window.server_page.state_heading.text()
        assert "running" in window.server_page.state_heading.text()
        assert "managed" in window.server_page.safety_kv._values["guarantees"].text().lower()

        assert window.overview_page.start_button.isEnabled() is False
        assert window.overview_page.stop_button.isEnabled() is True
        assert window.overview_page.restart_button.isEnabled() is True
        assert window.server_page.start_button.isEnabled() is False
        assert window.server_page.stop_button.isEnabled() is True
        assert window.server_page.restart_button.isEnabled() is True

        assert window.console_page.stream_badge.text() == "Running"
        assert window.console_page.save_world_button.isEnabled() is True
        assert window.console_page.reload_whitelist_button.isEnabled() is True
        assert window.console_page.list_players_button.isEnabled() is True
        assert window.overview_page.save_world_button.isEnabled() is True

        # Diagnostics & Performance populated without systemd errors
        assert window._last_health is not None and window._last_health.pid == int(real_pid)
        assert window.performance_service.current_snapshot().latest_sample is not None
        assert window.performance_service.current_snapshot().latest_sample.rss_bytes is not None
        assert window.performance_service.current_snapshot().thresholds.mem_warn_mib > 1800.0
        assert window.restore_page._server_status is not None
        assert window.restore_page._server_status.is_active is True

        # Trigger live quick action
        assert window.managed_runner.send_save_all() is True
        assert _wait_until(lambda: any("ECHO:save-all" in ln for ln in window.console_page.buffered_lines))

        # Second poll yields cumulative CPU nsec & interval CPU %
        time.sleep(0.35)
        window.refresh()
        assert _wait_until(
            lambda: (
                window.performance_service.current_snapshot().latest_sample is not None
                and window.performance_service.current_snapshot().latest_sample.instant_cpu_percent is not None
            ),
            timeout_ms=5000,
        )

        # 4. Graceful stop -> deactivating/stopping -> inactive/stopped
        assert window.managed_runner.control_server("stop") is True
        assert "deactivating" in seen_states
        assert _wait_until(
            lambda: window.managed_runner.active_state == "inactive"
            and not window.managed_runner.is_running
        )
        window.refresh()
        assert window.statusBar().currentMessage() == "System information updated."
        assert window.overview_page.server_kv._values["pid"].text() == "—"
        assert window.server_page.details_kv._values["pid"].text() == "—"
        assert "INACTIVE" in window.server_page.state_heading.text()
        assert window.overview_page.start_button.isEnabled() is True
        assert window.overview_page.stop_button.isEnabled() is False
        assert window.overview_page.restart_button.isEnabled() is False
        assert window.console_page.stream_badge.text() == "Stopped"
        assert window.console_page.save_world_button.isEnabled() is False
        assert window.console_page.reload_whitelist_button.isEnabled() is False
        assert window.console_page.list_players_button.isEnabled() is False
        assert window.restore_page._server_status.active_state == "inactive"

        # 5. Restart transitions cleanly back to active with a new PID
        assert window.managed_runner.control_server("restart") is True
        assert _wait_until(lambda: window.managed_runner.active_state == "active")
        assert window.overview_page.stop_button.isEnabled() is True
        assert window.console_page.stream_badge.text() == "Running"

        # Stop cleanly & assert zero slot exceptions
        monkeypatch.setattr(
            QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
        )
        window.close()
        assert slot_errors == []
    finally:
        sys.excepthook = old_hook
        window.managed_runner.cleanup()
        window.server_diagnostics.cleanup()


def test_main_window_managed_process_perf_thresholds_scale_with_ram(tmp_path):
    _app = QApplication.instance() or QApplication([])
    managed_4g = ServerProfile(
        profile_id="m4g",
        name="4G Managed",
        server_dir=str(tmp_path),
        runner_mode="managed_process",
        max_ram_mib=4096,
    )
    systemd_prof = ServerProfile(
        profile_id="sys",
        name="Systemd",
        server_dir=str(tmp_path),
        runner_mode="systemd_user",
        systemd_unit="minecraft-server.service",
        max_ram_mib=4096,
    )
    defaults = AppSettings()
    scaled = MainWindow._build_perf_thresholds(defaults, managed_4g)
    assert scaled.mem_warn_mib == 3482.0
    assert scaled.mem_crit_mib == 4096.0

    # systemd_user remains unchanged at stock defaults
    sys_thresh = MainWindow._build_perf_thresholds(defaults, systemd_prof)
    assert sys_thresh.mem_warn_mib == 1800.0
    assert sys_thresh.mem_crit_mib == 2200.0

    # Explicit user override is respected even on managed_process
    custom = AppSettings.from_mapping({
        "perf_mem_warn_mib": 1536,
        "perf_mem_crit_mib": 2560,
    })
    custom_thresh = MainWindow._build_perf_thresholds(custom, managed_4g)
    assert custom_thresh.mem_warn_mib == 1536.0
    assert custom_thresh.mem_crit_mib == 2560.0
