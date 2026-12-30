"""Tests for non-destructive safe world restore, rollback, and dual-mode UI gating."""

from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox
import pytest

from leoworld_control_center.core.backup import LOW_DISK_THRESHOLD_BYTES
from leoworld_control_center.core.backup_verify import verify_backup_snapshot
from leoworld_control_center.core.safe_restore import (
    SafeRestoreService,
    execute_safe_restore,
    validate_safe_restore_plan,
)
from leoworld_control_center.models.backup_status import (
    BackupEntry,
    BackupInventory,
)
from leoworld_control_center.models.diagnostics import NetworkStatus
from leoworld_control_center.models.restore import SafeRestorePlan, SafeRestoreResult
from leoworld_control_center.models.server_status import ServerStatus
from leoworld_control_center.ui.components.restore_confirm_dialog import (
    SafeRestoreConfirmDialog,
)
from leoworld_control_center.ui.pages.backups_page import BackupsPage
from leoworld_control_center.ui.pages.restore_page import RestorePage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_classic_snapshot(root: Path, marker: str = "backup") -> Path:
    world = root / "world"
    region = world / "region"
    region.mkdir(parents=True, exist_ok=True)
    (world / "level.dat").write_bytes(f"level-{marker}".encode("utf-8"))
    (region / "r.0.0.mca").write_bytes(b"region-data-" + marker.encode("utf-8"))
    (root / "server.properties").write_text(
        f"motd={marker}\nserver-port=25565\n", encoding="utf-8"
    )
    return root


def _make_mc26_snapshot(root: Path, marker: str = "mc26") -> Path:
    world = root / "world"
    region = world / "dimensions" / "minecraft" / "overworld" / "region"
    region.mkdir(parents=True, exist_ok=True)
    (world / "level.dat").write_bytes(f"level-{marker}".encode("utf-8"))
    (region / "r.0.0.mca").write_bytes(b"modern-region-" + marker.encode("utf-8"))
    (root / "server.properties").write_text(
        f"motd={marker}\nserver-port=25565\n", encoding="utf-8"
    )
    return root


def _plenty_disk(_path: Path) -> int:
    return LOW_DISK_THRESHOLD_BYTES + (2 * 1024 ** 3)


def _setup_workspace(tmp_path: Path, modern: bool = False) -> tuple[Path, Path, Path]:
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    snap = backup_root / "20261230-040000"
    if modern:
        _make_mc26_snapshot(snap, marker="snapshot")
    else:
        _make_classic_snapshot(snap, marker="snapshot")

    target = tmp_path / "server"
    _make_classic_snapshot(target, marker="live")
    return backup_root, snap, target


def test_preflight_refuses_server_running(tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path)
    plan, err = validate_safe_restore_plan(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=True,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan is None
    assert "Stop the server" in err


def test_preflight_refuses_port_listening(tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path)
    plan, err = validate_safe_restore_plan(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=True,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan is None
    assert "port" in err.lower()


def test_preflight_refuses_symlinked_snapshot_and_target(tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path)
    snap_link = backup_root / "snap_link"
    snap_link.symlink_to(snap)

    plan, err = validate_safe_restore_plan(
        snapshot_path=snap_link,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan is None
    assert "symlink" in err.lower()

    target_link = tmp_path / "target_link"
    target_link.symlink_to(target)
    plan2, err2 = validate_safe_restore_plan(
        snapshot_path=snap,
        target_dir=target_link,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan2 is None
    assert "symlink" in err2.lower()


def test_preflight_refuses_escaping_snapshot_and_overlap(tmp_path: Path):
    backup_root, _snap, target = _setup_workspace(tmp_path)
    outside = _make_classic_snapshot(tmp_path / "outside_snap", marker="outside")

    plan, err = validate_safe_restore_plan(
        snapshot_path=outside,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan is None
    assert "strictly inside" in err

    nested_target = _make_classic_snapshot(backup_root / "nested_target", marker="live")
    snap_inside = _make_classic_snapshot(backup_root / "valid_snap", marker="snap")
    plan2, err2 = validate_safe_restore_plan(
        snapshot_path=snap_inside,
        target_dir=nested_target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan2 is None
    assert "overlap" in err2.lower()


def test_preflight_refuses_failed_verification(tmp_path: Path):
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    bad_snap = backup_root / "20261230-bad"
    (bad_snap / "world").mkdir(parents=True)
    # Missing level.dat and region directory
    target = _make_classic_snapshot(tmp_path / "server", marker="live")

    plan, err = validate_safe_restore_plan(
        snapshot_path=bad_snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan is None
    assert "verification failed" in err.lower()


def test_preflight_refuses_low_disk_and_unknown_disk(tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path)

    plan, err = validate_safe_restore_plan(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=lambda _p: LOW_DISK_THRESHOLD_BYTES - 1,
        timestamp="20261230-100000",
    )
    assert plan is None
    assert "disk space" in err.lower()

    plan2, err2 = validate_safe_restore_plan(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=lambda _p: None,
        timestamp="20261230-100000",
    )
    assert plan2 is None
    assert "disk space" in err2.lower()


def test_preflight_refuses_existing_safety_backup_path(tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path)
    existing = tmp_path / "server.pre-restore-20261230-100000"
    existing.mkdir()

    plan, err = validate_safe_restore_plan(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-100000",
    )
    assert plan is None
    assert "already exists" in err.lower()


def test_execute_happy_path_classic_and_preserves_safety_copy(tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path, modern=False)
    stamp = "20261230-101500"
    expected_safety = tmp_path / f"server.pre-restore-{stamp}"

    result = execute_safe_restore(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp=stamp,
    )

    assert result.success is True
    assert result.rolled_back is False
    assert result.safety_backup_path == str(expected_safety)
    assert (target / "world" / "level.dat").read_bytes() == b"level-snapshot"
    assert (expected_safety / "world" / "level.dat").read_bytes() == b"level-live"


def test_safe_restore_service_async_mc26_layout(qapp, tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path, modern=True)
    stamp = "20261230-102000"
    service = SafeRestoreService(available_bytes_fn=_plenty_disk)
    results: list[SafeRestoreResult] = []
    loop = QEventLoop()

    def _on_done(res: SafeRestoreResult) -> None:
        results.append(res)
        loop.quit()

    service.restore_finished.connect(_on_done)
    started = service.start_restore(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        timestamp=stamp,
    )
    assert started is True
    assert service.is_running is True

    # Reject concurrent restore while running.
    assert (
        service.start_restore(
            snapshot_path=snap,
            target_dir=target,
            backup_root=backup_root,
            is_running=False,
            port_listening=False,
            timestamp="20261230-102001",
        )
        is False
    )

    QTimer.singleShot(10000, loop.quit)
    loop.exec()
    service.cleanup()

    assert len(results) == 1
    res = results[0]
    assert res.success is True
    assert res.rolled_back is False
    assert (
        target / "world" / "dimensions" / "minecraft" / "overworld" / "region" / "r.0.0.mca"
    ).exists()
    safety = Path(res.safety_backup_path)
    assert safety.exists()
    assert (safety / "world" / "level.dat").read_bytes() == b"level-live"


def test_execute_automatic_rollback_on_copy_failure_and_exception(tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path)
    stamp = "20261230-103000"
    safety = tmp_path / f"server.pre-restore-{stamp}"

    def _failing_copy(_src: Path, dst: Path) -> tuple[bool, str]:
        (dst / "world").mkdir(parents=True, exist_ok=True)
        (dst / "world" / "level.dat").write_bytes(b"corrupt-partial")
        return False, "simulated disk full"

    result = execute_safe_restore(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp=stamp,
        copy_fn=_failing_copy,
    )

    assert result.success is False
    assert result.rolled_back is True
    assert "simulated disk full" in result.error
    assert not safety.exists()
    assert (target / "world" / "level.dat").read_bytes() == b"level-live"

    def _raising_copy(_src: Path, dst: Path) -> tuple[bool, str]:
        dst.mkdir(parents=True, exist_ok=True)
        raise RuntimeError("boom")

    result2 = execute_safe_restore(
        snapshot_path=snap,
        target_dir=target,
        backup_root=backup_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=_plenty_disk,
        timestamp="20261230-103001",
        copy_fn=_raising_copy,
    )
    assert result2.success is False
    assert result2.rolled_back is True
    assert (target / "world" / "level.dat").read_bytes() == b"level-live"


def test_confirm_dialog_checkbox_gating_and_mode_details(qapp, tmp_path: Path):
    plan = SafeRestorePlan(
        snapshot_path=str(tmp_path / "backups" / "20261230-040000"),
        target_dir=str(tmp_path / "server"),
        safety_backup_path=str(tmp_path / "server.pre-restore-20261230-100000"),
        verified_structure=True,
        estimated_bytes=123456,
    )

    simple_dlg = SafeRestoreConfirmDialog(
        plan,
        snapshot_name="20261230-040000",
        verification_summary="Verified structure",
        advanced_mode=False,
    )
    assert "nothing is permanently deleted" in simple_dlg.assurance_banner.label.text()
    assert simple_dlg.confirm_checkbox.isChecked() is False
    assert simple_dlg.restore_button.isEnabled() is False
    assert simple_dlg.details_card.isHidden() is True

    simple_dlg.details_toggle.setChecked(True)
    assert simple_dlg.details_card.isHidden() is False

    simple_dlg.confirm_checkbox.setChecked(True)
    assert simple_dlg.restore_button.isEnabled() is True
    simple_dlg.confirm_checkbox.setChecked(False)
    assert simple_dlg.restore_button.isEnabled() is False

    adv_dlg = SafeRestoreConfirmDialog(
        plan,
        snapshot_name="20261230-040000",
        verification_summary="Verified structure",
        advanced_mode=True,
    )
    assert adv_dlg.details_card.isHidden() is False
    assert adv_dlg.restore_button.isEnabled() is False


def test_backups_page_restore_button_gating(qapp, tmp_path: Path):
    backup_root, snap, _target = _setup_workspace(tmp_path)
    entry = BackupEntry(
        name=snap.name,
        path=str(snap),
        category="daily",
        timestamp_display="2026-12-30 04:00:00",
        sort_timestamp=1700000000.0,
        size_bytes=4096,
        has_world_level=True,
    )
    inv = BackupInventory(
        backup_root=str(backup_root),
        script_path="",
        script_exists=False,
        root_exists=True,
        entries=(entry,),
    )

    page = BackupsPage()
    assert page.restore_button.isEnabled() is False

    # Allowed but no snapshot selected -> disabled
    page.set_restore_allowed(True)
    assert page.restore_button.isEnabled() is False

    # Populate inventory (auto-selects row 0) -> enabled
    page.update_inventory(inv)
    assert page.restore_button.isEnabled() is True

    emitted: list[str] = []
    page.restore_requested.connect(emitted.append)
    page.restore_button.click()
    assert emitted == [str(snap)]

    # Disallowed (e.g. server running or port listening) -> disabled
    page.set_restore_allowed(False, "Server running")
    assert page.restore_button.isEnabled() is False


def test_restore_page_keeps_manual_steps_and_gates_safe_restore(qapp, tmp_path: Path):
    backup_root, snap, target = _setup_workspace(tmp_path, modern=True)
    entry = BackupEntry(
        name=snap.name,
        path=str(snap),
        category="daily",
        timestamp_display="2026-12-30 04:00:00",
        sort_timestamp=1700000000.0,
        size_bytes=4096,
        has_world_level=True,
    )
    ver = verify_backup_snapshot(snap, backup_name=snap.name, size_bytes=4096)
    inv = BackupInventory(
        backup_root=str(backup_root),
        script_path="",
        script_exists=False,
        root_exists=True,
        entries=(entry,),
        available_bytes=LOW_DISK_THRESHOLD_BYTES * 2,
    )

    page = RestorePage(target_dir=target)
    page.update_inventory(inv)
    assert page.run_safe_restore_button.isEnabled() is False

    page.update_verifications({str(snap): ver})
    # Server status still unknown -> disabled
    assert page.run_safe_restore_button.isEnabled() is False

    # Server active -> disabled
    page.update_preflight_context(
        server_status=ServerStatus(unit_name="test.service", active_state="active", sub_state="running"),
        network_status=NetworkStatus(server_listening=False),
        dest_available_bytes=LOW_DISK_THRESHOLD_BYTES * 2,
    )
    assert page.run_safe_restore_button.isEnabled() is False

    # Server stopped + port free + verified snapshot -> enabled (even with existing target dir)
    page.update_preflight_context(
        server_status=ServerStatus(unit_name="test.service", active_state="inactive", sub_state="dead"),
        network_status=NetworkStatus(server_listening=False),
        dest_available_bytes=LOW_DISK_THRESHOLD_BYTES * 2,
    )
    assert page.run_safe_restore_button.isEnabled() is True

    # Manual CLI steps remain intact and populated
    manual_text = page.instructions_edit.toPlainText()
    assert "cp -a --reflink=auto -T --" in manual_text
    assert ".pre-restore-" in manual_text
    assert page.ack_checkbox is not None
    assert page.copy_button is not None

    emitted: list[str] = []
    page.restore_requested.connect(emitted.append)
    page.run_safe_restore_button.click()
    assert emitted == [str(snap)]

    # Restore in progress disables button
    page.set_restore_in_progress(True)
    assert page.run_safe_restore_button.isEnabled() is False


def test_mainwindow_blocks_actions_while_restore_running(qapp, tmp_path: Path, monkeypatch):
    from leoworld_control_center.core.settings import SettingsManager
    from leoworld_control_center.ui.main_window import MainWindow

    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    win = MainWindow(
        settings_manager=settings_mgr,
        auto_start=False,
        server_dir=tmp_path / "server",
    )
    warnings: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _p, _t, text: warnings.append(text)
    )
    try:
        # Simulate restore in flight without starting real IO.
        win.safe_restore_service._in_flight = True
        win._update_control_buttons()
        win._update_backup_now_button()

        assert win.overview_page.start_button.isEnabled() is False
        assert win.backups_page.restore_button.isEnabled() is False
        assert win.backups_page.backup_now_button.isEnabled() is False

        win.control("start")
        assert any("restore is currently in progress" in w.lower() for w in warnings)

        win.safe_restore_service._in_flight = False
        QCoreApplication.processEvents()
    finally:
        win.safe_restore_service.cleanup()
        win.close()
