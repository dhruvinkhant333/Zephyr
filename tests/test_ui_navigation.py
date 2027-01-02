import json
from unittest.mock import Mock

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QApplication, QMessageBox

from zephyr import __version__
from zephyr.core.players import compute_offline_uuid
from zephyr.core.settings import SettingsManager
from zephyr.models.backup_status import (
    BackupEntry,
    BackupHealthSummary,
    BackupInventory,
    BackupRunRecord,
)
from zephyr.models.diagnostics import (
    NetworkStatus,
    StorageStatus,
    TailscaleServeEndpoint,
    TailscaleServeStatus,
)
from zephyr.models.performance import HostMemoryStatus
from zephyr.models.server_status import ServerProcessHealth
from zephyr.ui.main_window import MainWindow
from zephyr.ui.navigation import NAV_ITEMS, SIMPLE_NAV_KEYS


def test_main_window_navigation_all_pages(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)

    # Prevent real journalctl invocation when visiting Live Console
    monkeypatch.setattr(window.logs, "fetch_history", lambda limit=500: True)
    monkeypatch.setattr(window.logs, "start_follow", lambda initial_lines=0: True)

    assert window.stack.count() == len(NAV_ITEMS)

    # Simple Mode is default: only 4 focused tabs are visible
    assert window.sidebar.is_advanced_mode is False
    visible_simple = {
        key for key, _lbl, _desc in NAV_ITEMS if not window.sidebar.button_for(key).isHidden()
    }
    assert visible_simple == SIMPLE_NAV_KEYS

    # Switching Advanced Mode ON reveals all 10 diagnostic/power-user tabs
    window.sidebar.advanced_mode_toggle.setChecked(True)
    assert window.sidebar.is_advanced_mode is True
    for key, _label, _desc in NAV_ITEMS:
        btn = window.sidebar.button_for(key)
        assert btn is not None
        assert btn.isHidden() is False
        btn.click()
        assert btn.isChecked() is True
        assert window.stack.currentWidget() is window._pages[key]

    # Switching back to Simple Mode while on an advanced-only page returns to Overview
    window.navigate_to("server")
    assert window.stack.currentWidget() is window.server_page
    window.sidebar.advanced_mode_toggle.setChecked(False)
    assert window.stack.currentWidget() is window.overview_page
    assert window.sidebar.button_for("server").isHidden() is True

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


def test_pages_render_real_model_updates(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)
    monkeypatch.setattr(window.server_diagnostics, "refresh", lambda **kwargs: True)

    window.update_server(
        {
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": "95506",
            "ActiveEnterTimestamp": "Fri 2026-12-11 15:48:38 IST",
            "LoadState": "loaded",
            "UnitFileState": "enabled",
            "MemoryCurrent": "1084891136",
            "NRestarts": "0",
        }
    )
    assert window.overview_page.start_button.isEnabled() is False
    assert window.overview_page.stop_button.isEnabled() is True
    assert window.server_page.start_button.isEnabled() is False
    assert window.server_page.stop_button.isEnabled() is True

    window.update_server_health(
        ServerProcessHealth(
            pid=95506,
            process_name="java",
            is_java=True,
            cpu_percent=1.7,
            mem_percent=6.7,
            rss_bytes=1086928 * 1024,
            uptime_seconds=5093,
            threads=39,
            proc_state="Ssl",
            players_online=0,
            players_max=5,
            slp_version="26.4",
            slp_available=True,
            slp_note="Verified via localhost status ping",
        )
    )
    assert window.overview_page.players_tile.value_label.text() == "0 / 5"
    assert window.server_page.health_badge.text() == "Java Healthy"

    inv = BackupInventory(
        backup_root=str(tmp_path),
        script_path=str(tmp_path / "minecraft-backup"),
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
        recent_runs=(
            BackupRunRecord(
                timestamp="2026-12-11 15:42:28",
                status="Success",
                summary="Verified backup completed",
                reported_size="2.3G",
            ),
        ),
        health=BackupHealthSummary(
            health_state="Healthy",
            summary_text="1 daily / 0 weekly automated snapshots",
            daily_count=1,
            weekly_count=0,
            manual_count=0,
            newest_timestamp="2026-12-11 15:42:28",
            oldest_timestamp="2026-12-11 15:42:28",
            latest_size_bytes=2363494400,
            average_size_bytes=2363494400,
            size_trend_text="Single snapshot (baseline)",
        ),
    )
    window.update_backup_inventory(inv)
    assert window.backups_page.table.rowCount() == 1
    assert window.backups_page.runs_table.rowCount() == 1
    assert window.backups_page.health_badge.text() == "Healthy"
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
            self_hostname="mc-host",
            tailscale_ips=("100.64.0.10",),
            server_listening=True,
            server_bind_addresses=("127.0.0.1:25565",),
        )
    )
    assert window.network_page.ts_badge.text() == "Running"
    assert window.network_page.mc_badge.text() == "Listening"

    # Regression check: updating MetricTile subtitles must never spawn floating top-level QLabel windows.
    app = QApplication.instance()
    visible_top_windows = [
        w for w in app.topLevelWidgets() if w.isVisible() and w is not window
    ]
    assert visible_top_windows == []
    top_labels = [
        w for w in app.topLevelWidgets() if w.metaObject().className() == "QLabel"
    ]
    assert top_labels == []

    window.close()


def test_ui_pages_use_canonical_version(tmp_path):
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)

    restore_banner = window.restore_page.warning_banner.label.text()
    restore_action = window.restore_page.detail_kv._values["action"].text()
    console_banner = window.console_page.notice_banner.label.text()

    assert f"v{__version__}" in restore_banner
    assert f"v{__version__}" in restore_action
    assert f"v{__version__}" in console_banner
    assert "0.1.0" not in restore_banner
    assert "0.1.0" not in restore_action
    assert "0.1.0" not in console_banner

    window.close()


def test_accessibility_metadata_and_keyboard_shortcuts(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)
    monkeypatch.setattr(window.logs, "fetch_history", lambda limit=500: True)
    monkeypatch.setattr(window.logs, "start_follow", lambda initial_lines=0: True)

    # 1. Sidebar focus policy & accessibility metadata
    for key, _label, _desc in NAV_ITEMS:
        btn = window.sidebar.button_for(key)
        assert btn is not None
        assert btn.focusPolicy() == Qt.FocusPolicy.StrongFocus
        assert btn.accessibleName().strip()
        assert btn.accessibleDescription().strip()

    # 2. Alt+1..Alt+0 shortcuts safely gated in Simple Mode, full access in Advanced Mode
    shortcut_seqs = {sc.key().toString(QKeySequence.SequenceFormat.PortableText): sc for sc in window._shortcuts}
    shortcut_seqs["Alt+2"].activated.emit()  # Server is advanced-only
    assert window.stack.currentWidget() is window.overview_page

    window.sidebar.advanced_mode_toggle.setChecked(True)
    for idx, (key, _label, _desc) in enumerate(NAV_ITEMS[:10], start=1):
        seq = f"Alt+{idx}" if idx <= 9 else "Alt+0"
        assert seq in shortcut_seqs
        shortcut_seqs[seq].activated.emit()
        assert window.stack.currentWidget() is window._pages[key]

    refresh_calls = []
    monkeypatch.setattr(window.systemd, "refresh_server", lambda *a, **kw: refresh_calls.append("server"))
    monkeypatch.setattr(window.systemd, "refresh_backup_timer", lambda *a, **kw: refresh_calls.append("timer"))
    monkeypatch.setattr(window.systemd, "refresh_backup_service", lambda *a, **kw: refresh_calls.append("backup_svc"))
    monkeypatch.setattr(window.backup_service, "refresh_inventory", lambda *a, **kw: refresh_calls.append("backup_inv"))
    monkeypatch.setattr(window.storage_service, "refresh", lambda *a, **kw: refresh_calls.append("storage"))
    monkeypatch.setattr(window.network_service, "refresh", lambda *a, **kw: refresh_calls.append("network"))
    monkeypatch.setattr(window.player_service, "refresh", lambda *a, **kw: refresh_calls.append("players"))
    monkeypatch.setattr(
        "zephyr.ui.main_window.read_server_config",
        lambda *a, **kw: window._server_config,
    )
    assert "Ctrl+R" in shortcut_seqs
    assert "F5" in shortcut_seqs
    shortcut_seqs["Ctrl+R"].activated.emit()
    assert "server" in refresh_calls and "network" in refresh_calls
    refresh_calls.clear()
    shortcut_seqs["F5"].activated.emit()
    assert "server" in refresh_calls and "storage" in refresh_calls

    # 3. Interactive controls across Stage 5 audited pages have accessible names and descriptions
    widgets = [
        window.overview_page.refresh_button,
        window.overview_page.start_button,
        window.overview_page.stop_button,
        window.overview_page.restart_button,
        window.overview_page.alerts_table,
        window.overview_page.clear_alerts_button,
        window.server_page.refresh_button,
        window.server_page.start_button,
        window.server_page.stop_button,
        window.server_page.restart_button,
        window.console_page.follow_button,
        window.console_page.pause_button,
        window.console_page.reload_button,
        window.console_page.scroll_bottom_button,
        window.console_page.clear_button,
        window.console_page.search_input,
        window.console_page.log_output,
        window.storage_page.refresh_button,
        window.storage_page.usage_bar,
        window.backups_page.verify_button,
        window.backups_page.refresh_button,
        window.backups_page.table,
        window.backups_page.runs_table,
        window.restore_page.refresh_button,
        window.restore_page.table,
        window.restore_page.preflight_table,
        window.restore_page.instructions_edit,
        window.restore_page.ack_checkbox,
        window.restore_page.copy_button,
        window.settings_page.theme_combo,
        window.settings_page.refresh_combo,
        window.settings_page.log_limit_combo,
        window.settings_page.auto_follow_check,
        window.settings_page.wrap_lines_check,
        window.settings_page.owner_username_edit,
        window.settings_page.reset_button,
        window.settings_page.perf_limit_combo,
        window.settings_page.cpu_warn_combo,
        window.settings_page.cpu_crit_combo,
        window.settings_page.mem_warn_combo,
        window.settings_page.mem_crit_combo,
        window.settings_page.sustained_combo,
        window.settings_page.notifications_enabled_check,
        window.settings_page.tray_icon_enabled_check,
        window.settings_page.notif_cooldown_combo,
        window.settings_page.notify_server_crash_check,
        window.settings_page.notify_backup_failure_check,
        window.settings_page.notify_low_disk_check,
        window.settings_page.notify_exposure_check,
        window.settings_page.notify_overload_check,
        window.sidebar.advanced_mode_toggle,
        window.overview_page.copy_join_button,
        window.overview_page.hardware_preset_badge,
        window.overview_page.host_ram_badge,
        window.players_page.friend_username_edit,
        window.players_page.add_friend_button,
        window.players_page.remove_friend_button,
        window.settings_page.ui_mode_combo,
        window.settings_page.hardware_profile_combo,
        window.settings_page.host_ram_warn_combo,
        window.settings_page.tuning_max_players_spin,
        window.settings_page.tuning_view_dist_spin,
        window.settings_page.tuning_sim_dist_spin,
        window.settings_page.tuning_difficulty_combo,
        window.settings_page.tuning_whitelist_check,
        window.settings_page.tuning_enforce_wl_check,
        window.settings_page.apply_laptop_preset_button,
        window.settings_page.apply_tuning_button,
        window.overview_page.invite_friends_button,
        window.overview_page.backup_on_stop_check,
        window.overview_page.keep_awake_badge,
        window.overview_page.auto_stop_badge,
        window.settings_page.keep_awake_check,
        window.settings_page.auto_stop_empty_combo,
        window.backups_page.backup_on_stop_check,
        window.backups_page.save_policy_button,
        window.network_page.privacy_mode_check,
        window.network_page.copy_ts_on_button,
        window.network_page.copy_ts_off_button,
    ]
    for w in widgets:
        assert w.accessibleName().strip(), f"Missing accessibleName on {w!r}"
        assert w.accessibleDescription().strip(), f"Missing accessibleDescription on {w!r}"

    window.close()


def test_simple_vs_advanced_visibility_mnemonic_and_invite_dialog(tmp_path):
    _app = QApplication.instance() or QApplication([])
    server_dir = tmp_path / "server"
    (server_dir / "mods").mkdir(parents=True)
    (server_dir / "mods" / "Geyser-Fabric-26.4.jar").write_bytes(b"")
    (server_dir / "server.properties").write_text(
        "server-ip=127.0.0.1\nserver-port=25565\nonline-mode=false\nwhite-list=false\n",
        encoding="utf-8",
    )

    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
        server_dir=server_dir,
    )
    window.refresh_server_config()

    # Mnemonic escaping displays literal '&'
    assert window.settings_page.apply_tuning_button.text() == "Preview && Apply Tuning"

    # Simple Mode hides deep diagnostic cards/rows
    assert window.overview_page.app_card.isHidden() is True
    assert window.overview_page.server_kv._values["unit"].isHidden() is True
    assert window.overview_page.server_kv._values["pid"].isHidden() is True
    assert window.overview_page.storage_kv._values["filesystem"].isHidden() is True
    assert window.overview_page.network_kv._values["listener"].isHidden() is True
    assert window.players_page.policy_card.isHidden() is True
    assert window.players_page.ops_card.isHidden() is True
    assert window.players_page.cache_card.isHidden() is True
    assert window.settings_page.perf_card.isHidden() is True
    assert window.settings_page.diag_card.isHidden() is True

    # Advanced Mode reveals all of them unchanged
    window.sidebar.advanced_mode_toggle.setChecked(True)
    assert window.overview_page.app_card.isHidden() is False
    assert window.overview_page.server_kv._values["unit"].isHidden() is False
    assert window.overview_page.storage_kv._values["filesystem"].isHidden() is False
    assert window.overview_page.network_kv._values["listener"].isHidden() is False
    assert window.players_page.policy_card.isHidden() is False
    assert window.players_page.ops_card.isHidden() is False
    assert window.players_page.cache_card.isHidden() is False
    assert window.settings_page.perf_card.isHidden() is False
    assert window.settings_page.diag_card.isHidden() is False

    # Crossplay badge visible + Invite Friends dialog shows danger banner & GeyserMC card
    assert window.overview_page.crossplay_badge.isHidden() is False
    dlg = window.overview_page.build_invite_dialog()
    assert dlg.safety_warning_banner.isHidden() is False
    assert dlg.crossplay_card.isHidden() is False
    assert dlg.mode_badge.text() == "Local-Only"
    dlg.close()

    window.close()


def test_tiered_and_idle_throttled_polling(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
    )
    window._auto_start = True

    heavy_calls = []
    fast_calls = []
    clock = [100.0]
    monkeypatch.setattr("zephyr.ui.main_window.time.monotonic", lambda: clock[0])
    monkeypatch.setattr(window.systemd, "refresh_server", lambda: fast_calls.append("server"))
    monkeypatch.setattr(window.systemd, "refresh_backup_timer", lambda: fast_calls.append("timer"))
    monkeypatch.setattr(window.systemd, "refresh_backup_service", lambda: fast_calls.append("bsvc"))
    monkeypatch.setattr(window, "_refresh_host_memory", lambda: fast_calls.append("ram"))
    monkeypatch.setattr(window.backup_service, "refresh_inventory", lambda: heavy_calls.append("backup"))
    monkeypatch.setattr(window.storage_service, "refresh", lambda: heavy_calls.append("storage"))

    # First refresh runs heavy scans (0 -> 100s >= 90s)
    window.refresh()
    assert heavy_calls == ["backup", "storage"]
    heavy_calls.clear()

    # 5s later: fast telemetry runs, heavy scans skipped
    clock[0] += 5.0
    window.refresh()
    assert heavy_calls == []
    assert "server" in fast_calls

    # 90s later: heavy scans run again
    clock[0] += 90.0
    window.refresh()
    assert heavy_calls == ["backup", "storage"]
    heavy_calls.clear()

    # Switching to idle throttles interval >= 30s and skips heavy scans
    window._set_idle_mode(True)
    assert window.refresh_timer.interval() >= 30_000
    clock[0] += 120.0
    window.refresh()
    assert heavy_calls == []

    # Resuming active restores configured interval and triggers immediate refresh
    fast_calls.clear()
    window._set_idle_mode(False)
    assert window.refresh_timer.interval() == window._settings.refresh_interval_seconds * 1000
    assert "server" in fast_calls
    assert heavy_calls == ["backup", "storage"]

    window._auto_start = False
    window.close()


def test_overview_host_play_hub_readiness_ram_warning_and_join_copy(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)
    monkeypatch.setattr(window.server_diagnostics, "refresh", lambda **kwargs: True)

    # Readiness transitions
    window.update_server({"ActiveState": "inactive", "SubState": "dead"})
    assert window.overview_page.server_badge.text() == "Stopped"

    window.update_server({"ActiveState": "active", "SubState": "running", "MainPID": "123"})
    assert window.overview_page.server_badge.text() == "Loading World..."

    window.update_server_health(ServerProcessHealth(slp_available=True, players_online=0, players_max=8))
    assert window.overview_page.server_badge.text() == "Ready for Players"

    window.update_server({"ActiveState": "deactivating", "SubState": "stop-sigterm"})
    assert window.overview_page.server_badge.text() == "Stopping..."

    window.update_server({"ActiveState": "failed", "SubState": "failed"})
    assert window.overview_page.server_badge.text() == "Failed"

    # Hardware preset badge sync
    assert "Host+Play Laptop" in window.overview_page.hardware_preset_badge.text()
    idx = window.settings_page.hardware_profile_combo.findData("dedicated_high_spec")
    window.settings_page.hardware_profile_combo.setCurrentIndex(idx)
    assert "Dedicated" in window.overview_page.hardware_preset_badge.text()

    # Host RAM indicator tones + Start confirmation warning when low
    window.update_host_memory(
        HostMemoryStatus(total_bytes=16 * 1024 ** 3, available_bytes=2 * 1024 ** 3)
    )
    assert "Low RAM" in window.overview_page.host_ram_badge.text()

    captured_prompts = []

    def fake_question(_parent, title, text, *_args):
        captured_prompts.append((title, text))
        return QMessageBox.StandardButton.Cancel

    monkeypatch.setattr(QMessageBox, "question", fake_question)
    window.control("start")
    assert len(captured_prompts) == 1
    assert "WARNING" in captured_prompts[0][1]
    assert "closing heavy apps" in captured_prompts[0][1].lower()

    window.update_host_memory(
        HostMemoryStatus(total_bytes=16 * 1024 ** 3, available_bytes=5 * 1024 ** 3)
    )
    assert "Moderate RAM" in window.overview_page.host_ram_badge.text()

    window.update_host_memory(
        HostMemoryStatus(total_bytes=16 * 1024 ** 3, available_bytes=9 * 1024 ** 3)
    )
    assert "RAM OK" in window.overview_page.host_ram_badge.text()

    # Copy Join Address: Local-Only fallback vs Private Tailnet Serve endpoint
    copied = []
    window.overview_page.join_address_copied.connect(copied.append)
    window.overview_page.copy_join_button.click()
    assert window.overview_page.join_mode_badge.text() == "Local-Only"
    assert copied[-1] == "127.0.0.1:25565"
    assert app.clipboard().text() == "127.0.0.1:25565"

    window.update_network(
        NetworkStatus(
            tailscale_installed=True,
            tailscale_running=True,
            backend_state="Running",
            self_dns_name="mc-host.example.ts.net",
            tailscale_ips=("100.64.0.10",),
            server_listening=True,
            server_bind_addresses=("127.0.0.1:25565",),
            tailscale_serve_configured=True,
            serve_status=TailscaleServeStatus(
                inspected=True,
                configured=True,
                tcp_endpoints=(
                    TailscaleServeEndpoint(
                        protocol="tcp",
                        listen_port=25565,
                        backend_target="127.0.0.1:25565",
                        targets_localhost_minecraft=True,
                        funnel_enabled=False,
                        host_port="mc-host.example.ts.net:25565",
                    ),
                ),
                funnel_enabled=False,
            ),
        )
    )
    window.overview_page.copy_join_button.click()
    assert window.overview_page.join_mode_badge.text() == "Private Tailnet"
    assert copied[-1] == "mc-host.example.ts.net:25565"

    window.close()


def test_ui_whitelist_and_tuning_confirm_and_cancel_flows(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    server_dir = tmp_path / "server"
    server_dir.mkdir()
    props = server_dir / "server.properties"
    props.write_text(
        "# comment\nserver-ip=127.0.0.1\nserver-port=25565\nonline-mode=false\n"
        "max-players=5\nview-distance=10\nsimulation-distance=10\ndifficulty=normal\n"
        "white-list=true\nenforce-whitelist=false\n",
        encoding="utf-8",
    )
    wl = server_dir / "whitelist.json"
    wl.write_text("[]\n", encoding="utf-8")

    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(
        settings_manager=settings_mgr,
        auto_start=False,
        server_dir=server_dir,
    )
    monkeypatch.setattr(window, "_refresh_players", lambda: None)

    # Cancel leaves whitelist untouched with no backup
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Cancel
    )
    window.players_page.friend_username_edit.setText("FriendOne")
    window.players_page.add_friend_button.click()
    assert json.loads(wl.read_text(encoding="utf-8")) == []
    assert list(server_dir.glob("whitelist.json.pre-change-*")) == []

    # Confirm adds FriendOne with exact-case offline UUIDv3
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes
    )
    window.players_page.add_friend_button.click()
    entries = json.loads(wl.read_text(encoding="utf-8"))
    assert entries == [{"uuid": compute_offline_uuid("FriendOne"), "name": "FriendOne"}]
    assert len(list(server_dir.glob("whitelist.json.pre-change-*"))) == 1

    # Apply Laptop Host+Play preset via SettingsPage button
    window.settings_page.apply_laptop_preset_button.click()
    updated_props = props.read_text(encoding="utf-8")
    assert "# comment" in updated_props
    assert "server-ip=127.0.0.1" in updated_props
    assert "max-players=8" in updated_props
    assert "view-distance=8" in updated_props
    assert "simulation-distance=6" in updated_props
    assert len(list(server_dir.glob("server.properties.pre-change-*"))) == 1

    # Remove FriendOne through PlayersPage handler
    window._on_whitelist_remove("FriendOne")
    assert json.loads(wl.read_text(encoding="utf-8")) == []

    window.close()


def test_batch_31_ui_polish_and_post_stop_refresh(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QHeaderView
    from zephyr.models.backup_status import (
        BackupVerificationResult,
        BackupVerificationState,
    )
    from zephyr.ui.pages.backups_page import compact_verification_note

    _app = QApplication.instance() or QApplication([])
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False)
    monkeypatch.setattr(window.server_diagnostics, "refresh", lambda **kwargs: True)

    # 1. Backups table column modes + concise notes + full summary tooltip
    hdr = window.backups_page.table.horizontalHeader()
    assert hdr.sectionResizeMode(0) == QHeaderView.ResizeMode.ResizeToContents
    assert hdr.sectionResizeMode(5) == QHeaderView.ResizeMode.Stretch

    ver_26x = BackupVerificationResult(
        backup_path="/tmp/b1",
        backup_name="20261229-040000",
        state=BackupVerificationState.VERIFIED_STRUCTURE,
        layout_type="full_server_nested",
        summary="Verified structure (level.dat, dimensions/minecraft/overworld/region/*.mca, server.properties, and metadata present; not a live boot/restorability guarantee).",
    )
    ver_classic = BackupVerificationResult(
        backup_path="/tmp/b2",
        backup_name="20261228-040000",
        state=BackupVerificationState.VERIFIED_STRUCTURE,
        layout_type="full_server_nested",
        summary="Verified structure (level.dat, region/*.mca, server.properties, and metadata present).",
    )
    ver_world = BackupVerificationResult(
        backup_path="/tmp/b3",
        backup_name="20261227-040000",
        state=BackupVerificationState.VERIFIED_STRUCTURE,
        layout_type="world_only",
        summary="Verified world-only structure.",
    )
    assert compact_verification_note(ver_26x) == "Verified (26.x layout)"
    assert compact_verification_note(ver_classic) == "Verified (classic)"
    assert compact_verification_note(ver_world) == "Verified (world-only)"

    entry1 = BackupEntry(
        name="20261229-040000",
        category="Daily",
        path="/tmp/b1",
        timestamp_display="2026-12-29 04:00:00",
        sort_timestamp=10.0,
        size_bytes=1024,
        has_world_level=True,
    )
    window.backups_page.update_inventory(
        BackupInventory(
            backup_root=str(tmp_path),
            script_path=str(tmp_path / "backup"),
            script_exists=True,
            root_exists=True,
            entries=(entry1,),
        )
    )
    window.backups_page.update_verifications({entry1.path: ver_26x})
    notes_item = window.backups_page.table.item(0, 5)
    assert notes_item.text() == "Verified (26.x layout)"
    assert notes_item.toolTip() == ver_26x.summary

    # 2. Overview row label switches between "Last Started" (stopped) and "Started" (active)
    window.update_server({"ActiveState": "inactive", "SubState": "dead"})
    assert window.overview_page.server_kv._key_labels["started"].text() == "Last Started"
    window.update_server({"ActiveState": "active", "SubState": "running", "MainPID": "555"})
    assert window.overview_page.server_kv._key_labels["started"].text() == "Started"

    # 3. Immediate network_service.refresh() after stop when backup_on_stop_enabled=True (even while idle)
    net_refreshes = []
    monkeypatch.setattr(window.network_service, "refresh", lambda: net_refreshes.append(True))
    window.overview_page.backup_on_stop_check.setChecked(True)
    window._set_idle_mode(True)
    window.backup_on_stop.arm()
    window.update_server({"ActiveState": "inactive", "SubState": "dead"})
    assert len(net_refreshes) == 1
    net_refreshes.clear()
    window.operation_finished("stop", True, "Server state verified: inactive.")
    assert len(net_refreshes) == 1

    # 4. InviteFriendsDialog Local-Only note (Simple Mode wording)
    dlg = window.overview_page.build_invite_dialog()
    assert dlg.local_only_note.isHidden() is False
    assert "only on this pc" in dlg.local_only_note.text().lower()
    dlg.close()

    # 5. Reset to Defaults confirms and respects Cancel; Simple/Advanced notification wording
    window.settings_page.theme_combo.setCurrentIndex(
        window.settings_page.theme_combo.findData("slate")
    )
    assert window._settings.theme == "slate"
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Cancel
    )
    window.settings_page.reset_button.click()
    assert window._settings.theme == "slate"

    assert "crash" in window.settings_page.notify_server_crash_check.text().lower()
    window.sidebar.advanced_mode_toggle.setChecked(True)
    assert "systemd" in window.settings_page.notify_server_crash_check.text().lower()

    window.close()


def test_batch_32_simple_mode_layout_and_plain_language(tmp_path):
    from PySide6.QtWidgets import QSizePolicy
    from zephyr.core.server_config import ServerConfigInfo
    from zephyr.models.players import PlayerDataState, PlayerInventory

    _app = QApplication.instance() or QApplication([])
    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
    )
    window.update_server_config(
        ServerConfigInfo(
            server_dir=str(tmp_path),
            properties_path=str(tmp_path / "server.properties"),
            exists=True,
            server_ip="127.0.0.1",
            server_port="25565",
            online_mode=False,
            whitelist=False,
        )
    )
    window.update_players(
        PlayerInventory(
            server_dir=str(tmp_path),
            directory_exists=True,
            data_state=PlayerDataState.CACHED_OFFLINE,
            state_label="Offline (Cached Files)",
            data_source_note="Server is stopped. Online player list is inactive.",
        )
    )

    # 1. OverviewPage: Network card spans 2 columns in Simple Mode, no footer/auth banner/ts_ip
    ov = window.overview_page
    idx = ov._summary_grid.indexOf(ov.network_card)
    assert ov._summary_grid.getItemPosition(idx) == (1, 0, 1, 2)
    assert ov.app_card.isHidden() is True
    assert ov._footer_notice.isHidden() is True
    assert ov.auth_banner.isHidden() is True
    assert ov.network_kv._values["ts_ip"].isHidden() is True
    assert ov.server_kv._key_labels["auth"].text() == "Login Check"
    assert ov.backup_kv._key_labels["timer"].text() == "Auto Backup"
    assert ov.network_kv._key_labels["reachability"].text() == "Friends Access"

    # 2. InviteFriendsDialog highlights playit.gg as Recommended · 1-Click · Auto-Off
    #    and offers Copy Turn ON/OFF Command buttons for optional Tailscale.
    simple_dlg = ov.build_invite_dialog()
    assert simple_dlg.mode_badge.text() == "This PC Only"
    assert "Friends-Only Lock is OFF" in simple_dlg.safety_warning_banner.label.text()
    assert "RECOMMENDED" in simple_dlg.recommended_badge.text().upper()
    assert "1-Click" in simple_dlg.recommended_badge.text()
    assert "Auto-Off" in simple_dlg.recommended_badge.text()
    assert "OPTION 2: TAILSCALE" in simple_dlg.ts_card.heading_label.text()
    assert "online-mode=false" not in simple_dlg.safety_warning_banner.label.text()
    clipboard = QApplication.clipboard()
    simple_dlg.copy_ts_on_button.click()
    assert clipboard.text() == "sudo systemctl start tailscaled && sudo tailscale up"
    assert simple_dlg.copy_ts_on_button.text() == "Copied!"
    simple_dlg.copy_ts_off_button.click()
    assert clipboard.text() == "sudo tailscale down && sudo systemctl stop tailscaled"
    assert simple_dlg.copy_ts_off_button.text() == "Copied!"
    simple_dlg.close()

    # 3. PlayersPage: hugs content, uses single context banner + collapsed diagnostics
    pp = window.players_page
    assert pp.wl_card.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Maximum
    assert pp.context_banner.isHidden() is True
    assert pp.policy_section.is_expanded is False
    assert pp.wl_card.heading_label.text() == "ALLOWED FRIENDS"
    assert pp.whitelist_table.isColumnHidden(1) is True
    assert pp.whitelist_table.isColumnHidden(2) is True
    assert "Start a session on Overview" in pp.online_status_label.text()

    # 4. BackupsPage: hides technical banner & systemd unit cards in Simple Mode, hosts policy drawer
    bp = window.backups_page
    assert bp.notice_banner.isHidden() is True
    assert bp.timer_card.isHidden() is True
    assert bp.service_card.isHidden() is True
    assert bp.policy_section.is_expanded is False
    assert bp.verify_section.is_expanded is False

    # 5. SettingsPage: plain labels in Simple Mode + Quick Links to Backups & Network
    sp = window.settings_page
    assert sp.keep_awake_check.text() == "Keep PC awake while playing"
    assert sp.tuning_card.heading_label.text() == "WORLD & PERFORMANCE TUNING"
    assert sp.tuning_whitelist_check.text() == "Friends-only mode (only listed friends can join)"

    # Toggle Advanced Mode ON -> all original layouts, banners, UUID columns, and technical labels restored
    window.sidebar.advanced_mode_toggle.setChecked(True)
    idx_adv = ov._summary_grid.indexOf(ov.network_card)
    assert ov._summary_grid.getItemPosition(idx_adv) == (1, 0, 1, 1)
    assert ov.app_card.isHidden() is False
    assert ov._footer_notice.isHidden() is False
    assert ov.auth_banner.isHidden() is False
    assert ov.network_kv._values["ts_ip"].isHidden() is False
    assert ov.server_kv._key_labels["auth"].text() == "Player Auth (online-mode)"

    adv_dlg = ov.build_invite_dialog()
    assert adv_dlg.mode_badge.text() == "Local-Only"
    assert "white-list=false" in adv_dlg.safety_warning_banner.label.text()
    adv_dlg.close()

    assert pp.context_banner.isHidden() is False
    assert pp.wl_card.heading_label.text() == "FRIENDS WHITELIST (whitelist.json)"
    assert pp.whitelist_table.isColumnHidden(1) is False
    assert pp.whitelist_table.isColumnHidden(2) is False

    assert bp.notice_banner.isHidden() is False
    assert bp.timer_card.isHidden() is False
    assert bp.service_card.isHidden() is False

    assert "systemd-inhibit" in sp.keep_awake_check.text()
    assert "server.properties" in sp.tuning_card.heading_label.text()
    assert "white-list=true" in sp.tuning_whitelist_check.text()

    window.close()


def test_collapsible_section_and_settings_quick_links(tmp_path):
    from PySide6.QtWidgets import QLabel
    from zephyr.ui.components import CollapsibleSection

    _app = QApplication.instance() or QApplication([])

    # CollapsibleSection preserves child state across collapse/expand toggles
    # and escapes literal '&' as '&&' so Qt does not render underscore mnemonics.
    section = CollapsibleSection("SETTINGS & POLICY", badge_text="2 Items", expanded=False)
    child = QLabel("preserved-value")
    section.body_layout.addWidget(child)
    assert section.is_expanded is False
    assert section.content.isHidden() is True
    assert section.toggle_button.text().startswith("▸")
    assert "SETTINGS && POLICY" in section.toggle_button.text()

    section.toggle_button.click()
    assert section.is_expanded is True
    assert section.content.isHidden() is False
    assert section.toggle_button.text().startswith("▾")
    assert child.text() == "preserved-value"

    section.toggle_button.click()
    assert section.is_expanded is False
    assert section.content.isHidden() is True
    assert child.text() == "preserved-value"

    # SettingsPage Quick Links jump directly to Backups (expanding policy) & Network
    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
    )
    try:
        assert window.settings_page.open_network_button.text() == "Privacy && Remote Access →"
        assert "&&" in window.backups_page.policy_section.toggle_button.text()
        assert "&&" in window.players_page.policy_section.toggle_button.text()
        window.navigate_to("settings")
        assert window.backups_page.policy_section.is_expanded is False
        window.settings_page.open_backup_policy_button.click()
        assert window.stack.currentWidget() is window.backups_page
        assert window.backups_page.policy_section.is_expanded is True

        window.navigate_to("settings")
        window.settings_page.open_network_button.click()
        assert window.stack.currentWidget() is window.network_page
    finally:
        window.close()


def test_guide_page_accessible_in_both_modes_with_beginner_sections(tmp_path):
    from PySide6.QtWidgets import QLabel

    _app = QApplication.instance() or QApplication([])
    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
    )
    try:
        guide_btn = window.sidebar.button_for("guide")
        assert guide_btn is not None
        assert guide_btn.text() == "User Guide"

        # Accessible in Simple Mode (default)
        assert window.sidebar.is_advanced_mode is False
        assert guide_btn.isHidden() is False
        guide_btn.click()
        assert window.stack.currentWidget() is window.guide_page

        # Still accessible after toggling Advanced Mode ON and back OFF
        window.sidebar.advanced_mode_toggle.setChecked(True)
        assert guide_btn.isHidden() is False
        window.navigate_to("guide")
        assert window.stack.currentWidget() is window.guide_page
        window.sidebar.advanced_mode_toggle.setChecked(False)
        assert guide_btn.isHidden() is False
        assert window.stack.currentWidget() is window.guide_page

        # Core beginner sections present in plain everyday language
        all_text = " ".join(
            lbl.text() for lbl in window.guide_page.findChildren(QLabel)
        )
        for heading in (
            "1. QUICK START",
            "2. DAILY PLAY FLOW",
            "3. PLAYING WITH FRIENDS",
            "4. BACKUPS & SAFE RESTORE",
            "5. SIMPLE MODE VS. ADVANCED MODE",
            "6. QUICK TROUBLESHOOTING",
        ):
            assert heading in all_text
        for phrase in (
            "Ready for Players",
            "Copy Join Address",
            "Stop Session",
            "Invite Friends",
            "Back Up Now",
            "Backup on Stop",
            "Restore Selected...",
            "safety copy",
            "25565",
        ):
            assert phrase in all_text
    finally:
        window.close()
