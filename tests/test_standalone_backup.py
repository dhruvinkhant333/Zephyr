"""Offline tests for StandaloneBackupService and BackupsPage Back Up Now gating."""

from pathlib import Path
from unittest.mock import Mock

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from leoworld_control_center.core.backup import LOW_DISK_THRESHOLD_BYTES
from leoworld_control_center.core.settings import SettingsManager
from leoworld_control_center.core.standalone_backup import StandaloneBackupService
from leoworld_control_center.models.profile import ServerProfile
from leoworld_control_center.models.tunnel import StandaloneBackupResult
from leoworld_control_center.ui.main_window import MainWindow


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


def test_standalone_backup_creates_snapshot_and_refuses_unsafe_conditions(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = tmp_path / "my-srv"
    (srv / "world").mkdir(parents=True)
    (srv / "world" / "level.dat").write_bytes(b"world-bytes")
    (srv / "server.properties").write_text("server-port=25565\n", encoding="utf-8")
    backups_root = tmp_path / "backups"

    prof = ServerProfile(
        profile_id="my-srv",
        name="My Server",
        server_dir=str(srv),
        backup_dir=str(backups_root),
        runner_mode="managed_process",
        port=25565,
    )

    svc = StandaloneBackupService(
        available_bytes_fn=lambda _p: 50 * 1024 ** 3,
    )
    results: list[StandaloneBackupResult] = []
    svc.backup_finished.connect(results.append)

    # Refuses while server is running
    assert svc.trigger_backup(prof, server_running=True, port_listening=False) is False
    assert results[-1].skipped_reason == "server_running"

    # Refuses while port is still listening
    assert svc.trigger_backup(prof, server_running=False, port_listening=True) is False
    assert results[-1].skipped_reason == "port_listening"

    # Refuses low disk
    low_svc = StandaloneBackupService(
        available_bytes_fn=lambda _p: LOW_DISK_THRESHOLD_BYTES - 1,
    )
    low_res: list[StandaloneBackupResult] = []
    low_svc.backup_finished.connect(low_res.append)
    assert low_svc.trigger_backup(prof, server_running=False, port_listening=False) is False
    assert low_res[-1].skipped_reason == "low_disk"

    # Refuses symlinked server directory
    link_srv = tmp_path / "link-srv"
    link_srv.symlink_to(srv)
    link_prof = ServerProfile.from_mapping({**prof.to_dict(), "server_dir": str(link_srv)})
    assert svc.trigger_backup(link_prof, server_running=False, port_listening=False) is False
    assert results[-1].skipped_reason == "unsafe_source"

    # Happy path creates timestamped non-destructive copy
    before_count = len(results)
    assert svc.trigger_backup(
        prof, server_running=False, port_listening=False, timestamp="20261229-180000"
    ) is True
    assert _wait_until(lambda: len(results) > before_count)
    assert results[-1].success is True
    snap = backups_root / "20261229-180000"
    assert (snap / "world" / "level.dat").read_bytes() == b"world-bytes"

    # Refuses overwriting existing snapshot with same timestamp
    assert svc.trigger_backup(
        prof, server_running=False, port_listening=False, timestamp="20261229-180000"
    ) is False
    assert results[-1].skipped_reason == "snapshot_exists"
    svc.cleanup()


def test_backup_on_stop_routes_managed_vs_systemd_and_ui_fixes(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False, server_dir=tmp_path)

    # Batch 4D live UI polish checks: non-duplicate KDE window title & crisp + button
    assert window.windowTitle() == "Host+Play Hub"
    assert window.sidebar.import_profile_button.width() >= 32
    assert "padding: 0px" in window.sidebar.import_profile_button.styleSheet()

    # Route backup-on-stop to standalone_backup_service for managed_process
    managed = ServerProfile(
        profile_id="m-bak",
        name="Managed Backup",
        server_dir=str(tmp_path),
        runner_mode="managed_process",
        port=25575,
    )
    window._active_profile = managed
    window._settings = window._settings.from_mapping({
        **window._settings.to_dict(),
        "backup_on_stop_enabled": True,
    })
    standalone_mock = Mock()
    systemd_mock = Mock()
    monkeypatch.setattr(window.standalone_backup_service, "trigger_backup", standalone_mock)
    monkeypatch.setattr(window.systemd, "trigger_backup", systemd_mock)

    window.backup_on_stop.arm()
    from leoworld_control_center.models.server_status import ServerStatus
    from leoworld_control_center.models.diagnostics import NetworkStatus

    window._last_server_status = ServerStatus(unit_name="m", active_state="inactive")
    window._network_status = NetworkStatus(server_listening=False, server_port=25575)
    window._maybe_trigger_backup_on_stop()
    standalone_mock.assert_called_once()
    systemd_mock.assert_not_called()

    # Back Up Now enabled only when stopped & port free
    window._server_active = True
    window._update_backup_now_button()
    assert window.backups_page.backup_now_button.isEnabled() is False
    window._server_active = False
    window._update_backup_now_button()
    assert window.backups_page.backup_now_button.isEnabled() is True

    window.close()
