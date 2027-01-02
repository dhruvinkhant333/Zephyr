"""Offline tests for StandaloneBackupService and BackupsPage Back Up Now gating."""

from pathlib import Path
from unittest.mock import Mock

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from zephyr.core.backup import LOW_DISK_THRESHOLD_BYTES
from zephyr.core.settings import SettingsManager
from zephyr.core.standalone_backup import (
    StandaloneBackupService,
    prune_old_standalone_snapshots,
)
from zephyr.models.profile import ServerProfile
from zephyr.models.settings import AppSettings
from zephyr.models.tunnel import StandaloneBackupResult
from zephyr.ui.main_window import MainWindow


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
    from zephyr.models.server_status import ServerStatus
    from zephyr.models.diagnostics import NetworkStatus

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


def test_prune_old_standalone_snapshots_keeps_newest_and_respects_guards(tmp_path):
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    outside = tmp_path / "outside-target"
    outside.mkdir()
    (outside / "keep.txt").write_text("safe", encoding="utf-8")

    # Four valid timestamped snapshots
    stamps = [
        "20261201-010000",
        "20261202-010000",
        "20261203-010000",
        "20261204-010000",
    ]
    for s in stamps:
        (backup_root / s).mkdir()

    # Non-matching directories, regular files, and symlink must all be ignored
    (backup_root / "manual-keep").mkdir()
    (backup_root / "20261201-000000-extra").mkdir()
    (backup_root / "20200101-000000").write_text("file-not-dir", encoding="utf-8")
    (backup_root / "notes.txt").write_text("notes", encoding="utf-8")
    (backup_root / "20190101-000000").symlink_to(outside)

    # keep_count == 0 disables pruning completely
    assert prune_old_standalone_snapshots(backup_root, 0) == ()
    assert prune_old_standalone_snapshots(backup_root, -3) == ()
    for s in stamps:
        assert (backup_root / s).is_dir()

    # protected_path is never deleted even if it is the oldest snapshot
    assert prune_old_standalone_snapshots(
        backup_root, 3, protected_path=backup_root / "20261201-010000"
    ) == ()
    assert (backup_root / "20261201-010000").is_dir()

    # Normal pruning keeps newest 2 valid directories and removes oldest 2
    pruned = prune_old_standalone_snapshots(
        backup_root, 2, protected_path=backup_root / "20261204-010000"
    )
    assert pruned == ("20261201-010000", "20261202-010000")
    assert not (backup_root / "20261201-010000").exists()
    assert not (backup_root / "20261202-010000").exists()
    assert (backup_root / "20261203-010000").is_dir()
    assert (backup_root / "20261204-010000").is_dir()

    # All non-matching entries, files, symlinks, and outside target remain intact
    assert (backup_root / "manual-keep").is_dir()
    assert (backup_root / "20261201-000000-extra").is_dir()
    assert (backup_root / "20200101-000000").is_file()
    assert (backup_root / "notes.txt").is_file()
    assert (backup_root / "20190101-000000").is_symlink()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "safe"


def test_standalone_backup_service_prunes_after_success_only(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = tmp_path / "srv"
    (srv / "world").mkdir(parents=True)
    (srv / "world" / "level.dat").write_bytes(b"data")
    backups_root = tmp_path / "backups"
    backups_root.mkdir()

    for old in ("20261201-000000", "20261202-000000", "20261203-000000"):
        (backups_root / old).mkdir()
    (backups_root / "manual-copy").mkdir()

    prof = ServerProfile(
        profile_id="srv",
        name="Srv",
        server_dir=str(srv),
        backup_dir=str(backups_root),
        runner_mode="managed_process",
        port=25565,
    )
    svc = StandaloneBackupService(
        available_bytes_fn=lambda _p: 50 * 1024 ** 3,
        retention_count=2,
    )
    results: list[StandaloneBackupResult] = []
    svc.backup_finished.connect(results.append)

    # Skipped/failed backup must NOT prune
    assert svc.trigger_backup(prof, server_running=True, port_listening=False) is False
    assert (backups_root / "20261201-000000").is_dir()
    assert (backups_root / "20261202-000000").is_dir()

    # Successful backup prunes oldest 2 and reports count in message
    before_count = len(results)
    assert svc.trigger_backup(
        prof, server_running=False, port_listening=False, timestamp="20261204-000000"
    ) is True
    assert _wait_until(lambda: len(results) > before_count)
    assert results[-1].success is True
    assert "pruned 2 old snapshots" in results[-1].message
    assert not (backups_root / "20261201-000000").exists()
    assert not (backups_root / "20261202-000000").exists()
    assert (backups_root / "20261203-000000").is_dir()
    assert (backups_root / "20261204-000000").is_dir()
    assert (backups_root / "manual-copy").is_dir()
    svc.cleanup()


def test_app_settings_standalone_backup_retention_defaults_and_validation(tmp_path):
    assert AppSettings.from_mapping({}).standalone_backup_retention == 7
    assert AppSettings.from_mapping({"standalone_backup_retention": 0}).standalone_backup_retention == 0
    assert AppSettings.from_mapping({"standalone_backup_retention": 14}).standalone_backup_retention == 14
    assert AppSettings.from_mapping({"standalone_backup_retention": -5}).standalone_backup_retention == 0
    assert AppSettings.from_mapping({"standalone_backup_retention": 250}).standalone_backup_retention == 100
    assert AppSettings.from_mapping({"standalone_backup_retention": True}).standalone_backup_retention == 7
    assert AppSettings.from_mapping({"standalone_backup_retention": "7"}).standalone_backup_retention == 7
    assert AppSettings.from_mapping({"standalone_backup_retention": 12}).to_dict()["standalone_backup_retention"] == 12

    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False, server_dir=tmp_path)
    assert window.backups_page.policy_section.is_expanded is False
    assert window.backups_page.standalone_retention_spin.value() == 7
    assert window.standalone_backup_service.retention_count == 7
    window.backups_page.standalone_retention_spin.setValue(0)
    idx_scope = window.backups_page.backup_scope_combo.findData("world_only")
    window.backups_page.backup_scope_combo.setCurrentIndex(idx_scope)
    idx_comp = window.backups_page.backup_compression_combo.findData("tar_gz")
    window.backups_page.backup_compression_combo.setCurrentIndex(idx_comp)
    window.backups_page.backup_max_storage_spin.setValue(5)
    window.backups_page.backup_exclude_edit.setText("logs,cache")
    window.backups_page.save_policy_button.click()
    assert window.standalone_backup_service.retention_count == 0
    assert window.standalone_backup_service.backup_scope == "world_only"
    assert window.standalone_backup_service.backup_compression == "tar_gz"
    assert window.standalone_backup_service.max_storage_gib == 5
    assert settings_mgr.current.standalone_backup_retention == 0
    assert settings_mgr.current.backup_scope == "world_only"
    assert settings_mgr.current.backup_compression == "tar_gz"
    assert settings_mgr.current.backup_max_storage_gib == 5
    assert settings_mgr.current.backup_exclude_patterns == "logs,cache"
    assert "World Only" in window.backups_page.policy_section.badge.text()
    assert "5 GiB cap" in window.backups_page.policy_section.badge.text()
    # In standalone / managed_process mode, Overview card reflects active backup format dynamically
    window._active_profile = ServerProfile(
        profile_id="managed-test",
        name="Managed Test",
        server_dir=str(tmp_path),
        runner_mode="managed_process",
    )
    window._sync_backup_mode_ui()
    assert window.overview_page.backup_kv._values["last"].text() == "Built-in .tar.gz archives"
    # Standalone copy reflects tar.gz archive format and retention count dynamically
    window.backups_page.set_backup_mode(standalone=True, retention_count=0)
    assert ".tar.gz" in window.backups_page.notice_banner.label.text()
    assert "Keep all snapshots" in window.backups_page.notice_banner.label.text()
    assert "reflink" not in window.backups_page.service_kv._values["state"].text().lower()
    assert ".tar.gz" in window.backups_page.service_kv._values["state"].text()
    # History card hidden in Simple Mode when standalone, visible in Advanced Mode / systemd mode
    window.backups_page.set_advanced_mode(False)
    assert window.backups_page.runs_card.isHidden() is True
    window.backups_page.set_advanced_mode(True)
    assert window.backups_page.runs_card.isHidden() is False
    window.backups_page.set_advanced_mode(False)
    window.backups_page.set_backup_mode(standalone=False)
    assert window.backups_page.runs_card.isHidden() is False
    # Switching back to reflink updates banner, service card, and overview card copy
    window.backups_page.set_backup_mode(standalone=True, retention_count=3, compression="reflink")
    assert "cp -a --reflink=auto" in window.backups_page.notice_banner.label.text()
    assert "Keep latest 3 snapshot(s)" in window.backups_page.notice_banner.label.text()
    assert "cp -a --reflink=auto" in window.backups_page.service_kv._values["state"].text()
    idx_reflink = window.backups_page.backup_compression_combo.findData("reflink")
    window.backups_page.backup_compression_combo.setCurrentIndex(idx_reflink)
    window.backups_page.save_policy_button.click()
    assert window.overview_page.backup_kv._values["last"].text() == "Built-in reflink backups"
    window.close()


def test_world_only_scope_custom_excludes_and_tar_gz_lifecycle(tmp_path):
    import tarfile
    from zephyr.core.backup import discover_backup_entries
    from zephyr.core.backup_verify import verify_backup_snapshot
    from zephyr.core.safe_restore import execute_safe_restore
    from zephyr.models.backup_status import BackupVerificationState

    _app = QApplication.instance() or QApplication([])
    srv = tmp_path / "mc-srv"
    (srv / "world" / "region").mkdir(parents=True)
    (srv / "world" / "level.dat").write_bytes(b"level-data")
    (srv / "world" / "region" / "r.0.0.mca").write_bytes(b"region-bytes")
    (srv / "libraries").mkdir()
    (srv / "libraries" / "heavy.jar").write_bytes(b"x" * 2048)
    (srv / "versions").mkdir()
    (srv / "versions" / "mc.jar").write_bytes(b"y" * 2048)
    (srv / "cache").mkdir()
    (srv / "cache" / "tmp.bin").write_bytes(b"z" * 1024)
    (srv / "logs").mkdir()
    (srv / "logs" / "latest.log").write_text("info\n", encoding="utf-8")
    (srv / "crash-reports").mkdir()
    (srv / "crash-reports" / "c.txt").write_text("crash\n", encoding="utf-8")
    (srv / "mods").mkdir()
    (srv / "mods" / "extra.jar").write_bytes(b"mod")
    (srv / "server.properties").write_text("server-port=25565\n", encoding="utf-8")
    (srv / "whitelist.json").write_text("[]\n", encoding="utf-8")
    (srv / "ops.json").write_text("[]\n", encoding="utf-8")
    (srv / "banned-players.json").write_text("[]\n", encoding="utf-8")
    (srv / "banned-ips.json").write_text("[]\n", encoding="utf-8")
    (srv / "offline-utils-auth.json").write_text('{"secret":"nope"}', encoding="utf-8")

    backups_root = tmp_path / "backups"
    prof = ServerProfile(
        profile_id="world-only",
        name="World Only",
        server_dir=str(srv),
        backup_dir=str(backups_root),
        runner_mode="managed_process",
        port=25565,
    )

    # 1. world_only directory snapshot skips libraries/versions/cache/logs/mods/secrets
    svc = StandaloneBackupService(
        available_bytes_fn=lambda _p: 50 * 1024 ** 3,
        backup_scope="world_only",
        backup_exclude_patterns="logs,cache,libraries,versions,crash-reports",
        backup_compression="reflink",
    )
    results: list[StandaloneBackupResult] = []
    svc.backup_finished.connect(results.append)
    assert svc.trigger_backup(
        prof, server_running=False, port_listening=False, timestamp="20270101-100000"
    ) is True
    assert _wait_until(lambda: len(results) == 1)
    assert results[-1].success is True

    snap_dir = backups_root / "20270101-100000"
    assert (snap_dir / "world" / "level.dat").is_file()
    assert (snap_dir / "server.properties").is_file()
    assert (snap_dir / "whitelist.json").is_file()
    assert (snap_dir / "ops.json").is_file()
    assert (snap_dir / "banned-players.json").is_file()
    assert (snap_dir / "banned-ips.json").is_file()
    for skipped in ("libraries", "versions", "cache", "logs", "crash-reports", "mods", "offline-utils-auth.json"):
        assert not (snap_dir / skipped).exists()

    # 2. tar_gz archive snapshot discovered, verified, and safely restorable
    svc.set_options(backup_compression="tar_gz", backup_scope="world_only")
    assert svc.trigger_backup(
        prof, server_running=False, port_listening=False, timestamp="20270101-110000"
    ) is True
    assert _wait_until(lambda: len(results) == 2)
    assert results[-1].success is True
    arc = backups_root / "20270101-110000.tar.gz"
    assert arc.is_file()

    with tarfile.open(arc, "r:gz") as tf:
        names = tf.getnames()
    assert "world/level.dat" in names
    assert "server.properties" in names
    assert all("libraries" not in n and "offline-utils-auth.json" not in n for n in names)

    discovered = discover_backup_entries(backups_root)
    arc_entries = [e for e in discovered if e.name == "20270101-110000.tar.gz"]
    assert len(arc_entries) == 1
    assert arc_entries[0].size_bytes == arc.stat().st_size

    ver = verify_backup_snapshot(arc)
    assert ver.state == BackupVerificationState.VERIFIED_STRUCTURE

    # Safe restore extracts .tar.gz while preserving safety copy
    restore_target = tmp_path / "restore-srv"
    restore_target.mkdir()
    (restore_target / "old.txt").write_text("old", encoding="utf-8")
    restore_res = execute_safe_restore(
        snapshot_path=arc,
        target_dir=restore_target,
        backup_root=backups_root,
        is_running=False,
        port_listening=False,
        available_bytes_fn=lambda _p: 50 * 1024 ** 3,
        timestamp="20270101-120000",
    )
    assert restore_res.success is True
    assert (restore_target / "world" / "level.dat").is_file()
    assert (tmp_path / "restore-srv.pre-restore-20270101-120000" / "old.txt").is_file()
    svc.cleanup()


def test_backup_max_storage_gib_prunes_oldest_and_protects_newest(tmp_path, monkeypatch):
    from zephyr.core import standalone_backup as sb

    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    s1 = backup_root / "20270101-010000"
    s2 = backup_root / "20270101-020000"
    s3 = backup_root / "20270101-030000"
    for d in (s1, s2, s3):
        d.mkdir()

    # Fake each snapshot as 1 GiB -> total 3 GiB, cap 2 GiB -> oldest (s1) pruned
    one_gib = 1024 ** 3
    monkeypatch.setattr(sb, "_snapshot_size_bytes", lambda _p: one_gib)

    pruned = prune_old_standalone_snapshots(
        backup_root,
        keep_count=0,  # count unlimited, cap-only pruning
        protected_path=s3,
        max_storage_gib=2,
    )
    assert pruned == ("20270101-010000",)
    assert not s1.exists()
    assert s2.is_dir()
    assert s3.is_dir()

    # Even if cap is 1 GiB and newest alone exceeds it, protected_path is NEVER deleted
    monkeypatch.setattr(sb, "_snapshot_size_bytes", lambda _p: 2 * one_gib)
    pruned2 = prune_old_standalone_snapshots(
        backup_root,
        keep_count=0,
        protected_path=s3,
        max_storage_gib=1,
    )
    assert pruned2 == ("20270101-020000",)
    assert not s2.exists()
    assert s3.is_dir()


def test_delete_backup_snapshot_rejects_traversal_and_symlink_escape(tmp_path):
    from zephyr.core.standalone_backup import delete_backup_snapshot

    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "keep.txt").write_text("safe", encoding="utf-8")

    # 1. Traversal outside backup_root refused
    ok, msg = delete_backup_snapshot(backup_root / ".." / "outside", backup_root)
    assert ok is False
    assert outside_dir.is_dir()

    # 2. Direct symlink escape refused
    sym_snap = backup_root / "20270101-010000"
    sym_snap.symlink_to(outside_dir)
    ok, msg = delete_backup_snapshot(sym_snap, backup_root)
    assert ok is False
    assert "symlink" in msg.lower()
    assert (outside_dir / "keep.txt").is_file()

    # 3. Deleting backup_root itself refused
    ok, _msg = delete_backup_snapshot(backup_root, backup_root)
    assert ok is False
    assert backup_root.is_dir()

    # 4. Non-archive regular file refused
    plain_file = backup_root / "notes.txt"
    plain_file.write_text("keep", encoding="utf-8")
    ok, _msg = delete_backup_snapshot(plain_file, backup_root)
    assert ok is False
    assert plain_file.is_file()

    # 5. Legitimate snapshot directory and .tar.gz archive succeed
    valid_dir = backup_root / "20270101-020000"
    valid_dir.mkdir()
    ok, _msg = delete_backup_snapshot(valid_dir, backup_root)
    assert ok is True
    assert not valid_dir.exists()

    valid_tar = backup_root / "20270101-030000.tar.gz"
    valid_tar.write_bytes(b"fake")
    ok, _msg = delete_backup_snapshot(valid_tar, backup_root)
    assert ok is True
    assert not valid_tar.exists()


def test_app_settings_custom_backup_and_privacy_defaults():
    defaults = AppSettings.from_mapping({})
    assert defaults.backup_scope == "full_server"
    assert defaults.backup_compression == "reflink"
    assert defaults.backup_max_storage_gib == 0
    assert defaults.privacy_mode_enabled is False

    custom = AppSettings.from_mapping({
        "backup_scope": "world_only",
        "backup_compression": "tar_gz",
        "backup_exclude_patterns": "logs, ../bad, cache, logs, a/b",
        "backup_max_storage_gib": 999,
        "privacy_mode_enabled": True,
    })
    assert custom.backup_scope == "world_only"
    assert custom.backup_compression == "tar_gz"
    assert custom.backup_exclude_patterns == "logs,cache"
    assert custom.backup_max_storage_gib == 500
    assert custom.privacy_mode_enabled is True
