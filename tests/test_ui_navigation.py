from unittest.mock import Mock

from PySide6.QtWidgets import QApplication, QMessageBox

from leoworld_control_center.core.settings import SettingsManager
from leoworld_control_center.models.backup_status import BackupEntry, BackupInventory
from leoworld_control_center.models.diagnostics import NetworkStatus, StorageStatus
from leoworld_control_center.ui.main_window import MainWindow
from leoworld_control_center.ui.navigation import NAV_ITEMS


def test_main_window_navigation_all_pages(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)

    # Prevent real journalctl invocation when visiting Live Console
    monkeypatch.setattr(window.logs, "fetch_history", lambda limit=500: True)
    monkeypatch.setattr(window.logs, "start_follow", lambda initial_lines=0: True)

    assert window.stack.count() == len(NAV_ITEMS)

    for key, _label, _desc in NAV_ITEMS:
        btn = window.sidebar.button_for(key)
        assert btn is not None
        btn.click()
        assert btn.isChecked() is True
        assert window.stack.currentWidget() is window._pages[key]

    window.close()


def test_control_requires_confirmation_and_cancel_does_not_run(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)

    control_mock = Mock()
    monkeypatch.setattr(window.systemd, "control_server", control_mock)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Cancel,
    )

    window.control("stop")
    control_mock.assert_not_called()
    window.close()


def test_pages_render_real_model_updates(tmp_path):
    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)

    window.update_server(
        {
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": "95506",
            "ActiveEnterTimestamp": "Fri 2026-12-11 15:48:38 IST",
            "LoadState": "loaded",
            "UnitFileState": "enabled",
        }
    )
    assert window.overview_page.start_button.isEnabled() is False
    assert window.overview_page.stop_button.isEnabled() is True
    assert window.server_page.start_button.isEnabled() is False
    assert window.server_page.stop_button.isEnabled() is True

    inv = BackupInventory(
        backup_root=str(tmp_path),
        script_path=str(tmp_path / "leoworld-backup"),
        script_exists=True,
        root_exists=True,
        entries=(
            BackupEntry(
                name="20261211-154228",
                category="Daily",
                path=str(tmp_path / "20261211-154228"),
                timestamp_display="2026-12-11 15:42:28",
                sort_timestamp=100.0,
                size_bytes=2363494400,
                has_world_level=True,
            ),
        ),
        total_size_bytes=2363494400,
        available_bytes=65474449408,
    )
    window.update_backup_inventory(inv)
    assert window.backups_page.table.rowCount() == 1
    assert window.restore_page.table.rowCount() == 1

    window.update_storage(
        StorageStatus(
            mount_point="/home",
            source_device="/dev/mapper/luks-test",
            filesystem_type="btrfs",
            total_bytes=200 * 1024 ** 3,
            used_bytes=120 * 1024 ** 3,
            available_bytes=80 * 1024 ** 3,
            usage_percent=60.0,
            compression="zstd:1",
            btrfs_available=True,
            btrfs_device_size=200 * 1024 ** 3,
            backup_dir_path=str(tmp_path),
            backup_dir_bytes=2 * 1024 ** 3,
        )
    )
    assert window.storage_page.usage_bar.value() == 60

    window.update_network(
        NetworkStatus(
            tailscale_installed=True,
            tailscale_running=True,
            tailscale_version="1.106.4",
            backend_state="Running",
            self_hostname="paladin",
            tailscale_ips=("100.93.142.89",),
            server_listening=True,
            server_bind_addresses=("127.0.0.1:25565",),
        )
    )
    assert window.network_page.ts_badge.text() == "Running"
    assert window.network_page.mc_badge.text() == "Listening"

    window.close()
