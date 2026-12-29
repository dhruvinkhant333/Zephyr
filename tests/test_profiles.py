"""Tests for universal ServerProfile models, ProfileManager, dynamic services, enforce-secure-profile, and UI profile switching."""

import builtins
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from leoworld_control_center.core.backup import BackupService
from leoworld_control_center.core.backup_verify import (
    assess_restore_preflight,
    build_manual_recovery_instructions,
)
from leoworld_control_center.core.config_writer import (
    apply_config_plan,
    plan_server_properties_edit,
)
from leoworld_control_center.core.logs import JournalLogClient
from leoworld_control_center.core.network import NetworkService
from leoworld_control_center.core.profiles import (
    ProfileManager,
    inspect_server_directory,
)
from leoworld_control_center.core.server_config import read_server_config
from leoworld_control_center.core.settings import SettingsManager
from leoworld_control_center.core.systemd import SystemdClient
from leoworld_control_center.models.backup_status import BackupEntry
from leoworld_control_center.models.config_edits import SafeServerTuning
from leoworld_control_center.models.diagnostics import NetworkStatus
from leoworld_control_center.models.players import PlayerDataState, PlayerInventory
from leoworld_control_center.models.profile import (
    DEFAULT_LEGACY_BACKUP_SERVICE,
    DEFAULT_LEGACY_BACKUP_TIMER,
    DEFAULT_LEGACY_PORT,
    DEFAULT_LEGACY_UNIT,
    ServerProfile,
    default_legacy_profile,
    slugify_profile_id,
    validate_port,
    validate_profile_id,
    validate_service_unit,
    validate_timer_unit,
)
from leoworld_control_center.models.server_status import ServerStatus
from leoworld_control_center.ui.components.profile_dialog import ImportServerDialog
from leoworld_control_center.ui.main_window import MainWindow


# ---------------------------------------------------------------------------
# 1. Domain Model & Validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_unit",
    [
        "-malicious.service",
        "--user.service",
        "../evil.service",
        "dir/my.service",
        "dir\\my.service",
        "space unit.service",
        "wrong.timer",
        "no_suffix",
        "bad;id.service",
    ],
)
def test_validate_service_unit_rejects_unsafe_names(bad_unit):
    with pytest.raises(ValueError):
        validate_service_unit(bad_unit)


@pytest.mark.parametrize(
    "bad_timer",
    [
        "-bad.timer",
        "../bad.timer",
        "sub/bad.timer",
        "bad unit.timer",
        "wrong.service",
    ],
)
def test_validate_timer_unit_rejects_unsafe_names(bad_timer):
    with pytest.raises(ValueError):
        validate_timer_unit(bad_timer)


@pytest.mark.parametrize("bad_port", [0, -1, 65536, 99999, True, False, "25565"])
def test_validate_port_rejects_invalid_values(bad_port):
    with pytest.raises(ValueError):
        validate_port(bad_port)


def test_server_profile_round_trip_and_legacy_defaults():
    legacy = default_legacy_profile()
    assert legacy.systemd_unit == DEFAULT_LEGACY_UNIT
    assert legacy.backup_timer == DEFAULT_LEGACY_BACKUP_TIMER
    assert legacy.backup_service == DEFAULT_LEGACY_BACKUP_SERVICE
    assert legacy.port == DEFAULT_LEGACY_PORT
    assert legacy.is_systemd_managed is True

    restored = ServerProfile.from_mapping(legacy.to_dict())
    assert restored == legacy

    standalone = ServerProfile(
        profile_id="friends-smp",
        name="Friends SMP",
        server_dir="/tmp/friends-smp",
        runner_mode="managed_process",
        systemd_unit="",
        port=25570,
    )
    assert standalone.is_systemd_managed is False
    assert ServerProfile.from_mapping(standalone.to_dict()) == standalone


def test_server_profile_rejects_invalid_fields():
    with pytest.raises(ValueError):
        validate_profile_id("-bad")
    with pytest.raises(ValueError):
        validate_profile_id("bad/id")
    assert slugify_profile_id("My Friends SMP 1.21!") == "my-friends-smp-1-21"

    with pytest.raises(ValueError):
        ServerProfile(profile_id="p1", name="", server_dir="/tmp/a")
    with pytest.raises(ValueError):
        ServerProfile(profile_id="p1", name="Test", server_dir=" ")
    with pytest.raises(ValueError):
        ServerProfile(
            profile_id="p1",
            name="Test",
            server_dir="/tmp/a",
            runner_mode="docker",  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError):
        ServerProfile(
            profile_id="p1",
            name="Test",
            server_dir="/tmp/a",
            systemd_unit="-evil.service",
        )


# ---------------------------------------------------------------------------
# 2. Atomic ProfileManager
# ---------------------------------------------------------------------------


def test_profile_manager_seeds_legacy_and_persists_atomically(tmp_path):
    _app = QApplication.instance() or QApplication([])
    profiles_file = tmp_path / "profiles.json"
    mgr = ProfileManager(profiles_path=profiles_file)

    active = mgr.load()
    assert active.profile_id == default_legacy_profile().profile_id
    assert len(mgr.profiles) == 1

    second = ServerProfile(
        profile_id="smp-two",
        name="SMP Two",
        server_dir=str(tmp_path / "smp-two"),
        runner_mode="managed_process",
        port=25566,
    )
    assert mgr.add_profile(second, set_active=True, persist=True) is True
    assert profiles_file.exists()
    leftovers = list(tmp_path.glob(".profiles-*.tmp"))
    assert leftovers == []

    reloaded = ProfileManager(profiles_path=profiles_file)
    assert reloaded.load().profile_id == "smp-two"
    assert len(reloaded.profiles) == 2

    # Switch active back and remove second
    assert reloaded.set_active_profile(active.profile_id) is True
    assert reloaded.active_profile_id == active.profile_id
    assert reloaded.remove_profile("smp-two") is True
    assert len(reloaded.profiles) == 1
    # Refuses removing the last remaining profile
    assert reloaded.remove_profile(active.profile_id) is False


def test_profile_manager_recovers_from_corrupt_json_and_bad_entries(tmp_path):
    _app = QApplication.instance() or QApplication([])
    profiles_file = tmp_path / "profiles.json"
    profiles_file.write_text("{not valid json", encoding="utf-8")

    mgr = ProfileManager(profiles_path=profiles_file)
    assert mgr.load().profile_id == default_legacy_profile().profile_id

    # Mix of valid and invalid entries keeps only valid ones
    profiles_file.write_text(
        json.dumps(
            {
                "version": 1,
                "active_profile_id": "missing-id",
                "profiles": [
                    {"profile_id": "bad", "systemd_unit": "-flag.service", "name": "Bad", "server_dir": "/tmp/x"},
                    {
                        "profile_id": "good-one",
                        "name": "Good One",
                        "server_dir": str(tmp_path / "good"),
                        "runner_mode": "managed_process",
                        "port": 25575,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    loaded = mgr.load()
    assert loaded.profile_id == "good-one"
    assert len(mgr.profiles) == 1


# ---------------------------------------------------------------------------
# 3. Safe Read-Only Directory Inspection
# ---------------------------------------------------------------------------


def test_inspect_server_directory_detects_layouts_and_never_opens_auth_secrets(
    tmp_path, monkeypatch
):
    fabric_dir = tmp_path / "fabric-smp"
    (fabric_dir / "world").mkdir(parents=True)
    (fabric_dir / "world" / "level.dat").write_bytes(b"fake")
    (fabric_dir / "mods").mkdir()
    (fabric_dir / "mods" / "fabric-api-0.1.jar").write_bytes(b"jar")
    (fabric_dir / "server.properties").write_text(
        "server-port=25577\nonline-mode=false\n", encoding="utf-8"
    )
    # Plant a decoy auth secret file — inspection must never open it.
    secret_file = fabric_dir / "offline-utils-auth.json"
    secret_file.write_text('{"password":"DO_NOT_READ"}', encoding="utf-8")

    real_open = builtins.open

    def guarded_open(file, *args, **kwargs):
        assert "offline-utils-auth" not in str(file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)

    info = inspect_server_directory(fabric_dir)
    assert info.exists is True
    assert info.has_server_properties is True
    assert info.server_port == 25577
    assert info.online_mode is False
    assert info.has_world is True
    assert info.world_layout == "world/level.dat"
    assert info.loader_hint == "fabric"
    assert info.has_mods_dir is True
    assert info.has_plugins_dir is False

    # Paper detection + flat level.dat layout
    paper_dir = tmp_path / "paper-box"
    (paper_dir / "plugins").mkdir(parents=True)
    (paper_dir / "paper-1.21.jar").write_bytes(b"jar")
    (paper_dir / "level.dat").write_bytes(b"fake")
    p_info = inspect_server_directory(paper_dir)
    assert p_info.loader_hint == "paper"
    assert p_info.world_layout == "level.dat"
    assert p_info.has_plugins_dir is True

    # Vanilla detection
    vanilla_dir = tmp_path / "vanilla-box"
    vanilla_dir.mkdir()
    (vanilla_dir / "server.jar").write_bytes(b"jar")
    assert inspect_server_directory(vanilla_dir).loader_hint == "vanilla"

    # Symlinked server directory is rejected
    link_dir = tmp_path / "symlink-server"
    link_dir.symlink_to(fabric_dir)
    s_info = inspect_server_directory(link_dir)
    assert s_info.exists is False
    assert "symlink" in s_info.error.lower()


# ---------------------------------------------------------------------------
# 4. Decoupled Core Services
# ---------------------------------------------------------------------------


def test_systemd_client_dynamic_units_and_allowlist_enforcement(monkeypatch):
    _app = QApplication.instance() or QApplication([])
    client = SystemdClient()
    captured: list[tuple[str, list[str]]] = []

    def fake_run(program, args, on_done, timeout_ms=None):
        captured.append((program, list(args)))
        return True

    monkeypatch.setattr(client._runner, "run", fake_run)

    # Switch to a custom profile's validated units
    client.set_units(
        server_unit="friends-smp.service",
        backup_timer="friends-backup.timer",
        backup_service="friends-backup.service",
    )
    assert client.control_server("start") is True
    assert captured[-1] == ("systemctl", ["--user", "start", "friends-smp.service"])

    client._active_operation = None
    assert client.trigger_backup() is True
    assert captured[-1] == ("systemctl", ["--user", "start", "friends-backup.service"])

    # Invalid / flag-injection unit names are rejected immediately
    with pytest.raises(ValueError):
        client.set_units(server_unit="-evil.service")

    # Empty units (standalone managed_process mode) no-op without spawning systemctl
    captured.clear()
    client.set_units(server_unit="", backup_timer="", backup_service="")
    called_back = []
    client.refresh_server(callback=called_back.append)
    client.refresh_backup_timer()
    client.refresh_backup_service()
    assert called_back == [None]
    assert client.control_server("start") is False
    assert client.trigger_backup() is False
    assert captured == []


def test_logs_network_backup_and_recovery_respect_active_profile(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])

    # JournalLogClient switches units cleanly and skips empty unit
    logs = JournalLogClient(unit_name="custom-mc.service")
    stop_mock = Mock()
    monkeypatch.setattr(logs, "stop_follow", stop_mock)
    logs.set_unit_name("")
    stop_mock.assert_called_once()
    assert logs.fetch_history(10) is False

    # NetworkService validates & switches Minecraft port
    net = NetworkService(minecraft_port=25580)
    captured_net: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(
        net._runner, "run", lambda prog, args, cb, timeout_ms=None: captured_net.append((prog, list(args))) or True
    )
    net.refresh()
    ss_calls = [args for prog, args in captured_net if prog == "ss"]
    assert ss_calls == [["-H", "-ltn", "sport = :25580"]]
    with pytest.raises(ValueError):
        net.set_minecraft_port(0)
    net.set_minecraft_port(25581)
    captured_net.clear()
    net.refresh()
    assert [args for prog, args in captured_net if prog == "ss"] == [
        ["-H", "-ltn", "sport = :25581"]
    ]

    # BackupService handles empty backup_root cleanly without spawning commands
    backup_svc = BackupService(backup_root=tmp_path, backup_service="custom-backup.service")
    emitted = []
    backup_svc.inventory_received.connect(emitted.append)
    backup_svc.set_context("", backup_service="")
    assert backup_svc.refresh_inventory() is True
    assert len(emitted) == 1
    assert emitted[0].backup_root == ""
    assert "No backup directory configured" in emitted[0].error

    # Recovery instructions & preflight use custom unit/port and omit systemctl when standalone
    entry = BackupEntry(
        name="20261229-120000",
        category="manual",
        path=str(tmp_path / "snap"),
        timestamp_display="2026-12-29 12:00:00",
        sort_timestamp=1.0,
    )
    steps_systemd = build_manual_recovery_instructions(
        entry,
        None,
        tmp_path / "srv",
        unit_name="custom-mc.service",
        port=25590,
    )
    assert "custom-mc.service" in steps_systemd
    assert "25590" in steps_systemd
    assert "leoworld-26.4.service" not in steps_systemd

    steps_standalone = build_manual_recovery_instructions(
        entry,
        None,
        tmp_path / "srv",
        unit_name="",
        port=25591,
    )
    assert "systemctl --user stop" not in steps_standalone
    assert "25591" in steps_standalone

    report = assess_restore_preflight(
        entry,
        None,
        ServerStatus(unit_name="custom-mc.service", active_state="inactive"),
        NetworkStatus(server_listening=False, server_port=25590),
        None,
        target_dir=tmp_path / "srv",
        unit_name="custom-mc.service",
        port=25590,
    )
    port_check = next(c for c in report.checks if c.key == "port_25565_free")
    assert "25590" in port_check.label


# ---------------------------------------------------------------------------
# 5. enforce-secure-profile Parsing, Atomic Writes & Settings UI
# ---------------------------------------------------------------------------


def test_enforce_secure_profile_parse_and_atomic_write(tmp_path):
    props = tmp_path / "server.properties"
    props.write_text(
        "# Server config comment\n"
        "server-ip=127.0.0.1\n"
        "online-mode=false\n"
        "enforce-secure-profile=true\n",
        encoding="utf-8",
    )
    cfg = read_server_config(tmp_path)
    assert cfg.online_mode is False
    assert cfg.enforce_secure_profile is True

    plan = plan_server_properties_edit(
        tmp_path,
        SafeServerTuning(enforce_secure_profile=False),
    )
    assert plan.requires_restart is True
    assert any(d.key == "enforce-secure-profile" and d.proposed == "false" for d in plan.diffs)

    result = apply_config_plan(tmp_path, plan)
    assert result.success is True
    updated_text = props.read_text(encoding="utf-8")
    assert "# Server config comment" in updated_text
    assert "server-ip=127.0.0.1" in updated_text
    assert "enforce-secure-profile=false" in updated_text
    assert read_server_config(tmp_path).enforce_secure_profile is False


def test_settings_page_secure_profile_checkbox_and_warning(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    props = tmp_path / "server.properties"
    props.write_text(
        "online-mode=false\nenforce-secure-profile=true\n", encoding="utf-8"
    )
    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(settings_manager=settings_mgr, auto_start=False, server_dir=tmp_path)
    monkeypatch.setattr(window, "_confirm_config_plan", lambda *args, **kwargs: False)

    sp = window.settings_page
    # Simple Mode default: checkbox means "Allow offline/non-Mojang chat" (inverse of enforce-secure-profile=true)
    assert sp.tuning_secure_profile_check.isChecked() is False
    assert "offline" in sp.tuning_secure_profile_check.text().lower()
    assert sp.tuning_secure_profile_warning.isHidden() is False

    # Toggling it ON in Simple Mode sets enforce_secure_profile=False and clears warning
    emitted: list[SafeServerTuning] = []
    sp.tuning_apply_requested.connect(emitted.append)
    sp.tuning_secure_profile_check.setChecked(True)
    assert sp.tuning_secure_profile_warning.isHidden() is True
    sp._emit_tuning_request()
    assert emitted[-1].enforce_secure_profile is False

    # Advanced Mode flips semantics cleanly to match enforce-secure-profile=true directly
    window.sidebar.advanced_mode_toggle.setChecked(True)
    assert "enforce-secure-profile=true" in sp.tuning_secure_profile_check.text()
    assert sp.tuning_secure_profile_check.isChecked() is False

    sp.tuning_secure_profile_check.setChecked(True)
    assert sp.tuning_secure_profile_warning.isHidden() is False
    sp._emit_tuning_request()
    assert emitted[-1].enforce_secure_profile is True

    window.close()


# ---------------------------------------------------------------------------
# 6. ImportServerDialog & MainWindow Profile Switching Isolation
# ---------------------------------------------------------------------------


def test_import_server_dialog_builds_standalone_and_systemd_profiles(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = tmp_path / "My-SMP"
    srv.mkdir()
    (srv / "server.properties").write_text("server-port=25588\nonline-mode=false\n", encoding="utf-8")
    (srv / "server.jar").write_bytes(b"jar")

    dialog = ImportServerDialog(existing_ids=frozenset({"my-smp"}))
    dialog.dir_edit.setText(str(srv))
    info = dialog.inspect_current_dir()
    assert info.exists is True
    assert dialog.name_edit.text() == "My-SMP"
    assert dialog.port_spin.value() == 25588

    # Blank unit -> managed_process standalone profile with deduplicated slug
    standalone = dialog.build_profile()
    assert standalone.runner_mode == "managed_process"
    assert standalone.is_systemd_managed is False
    assert standalone.profile_id == "my-smp-2"
    assert standalone.port == 25588

    # Supplying unit -> systemd_user profile
    dialog.systemd_unit_edit.setText("my-smp.service")
    managed = dialog.build_profile()
    assert managed.runner_mode == "systemd_user"
    assert managed.is_systemd_managed is True
    assert managed.systemd_unit == "my-smp.service"

    # Bad unit name raises ValueError
    dialog.systemd_unit_edit.setText("-evil.service")
    with pytest.raises(ValueError):
        dialog.build_profile()


def test_main_window_profile_switching_clears_stale_state(tmp_path):
    _app = QApplication.instance() or QApplication([])

    srv_a = tmp_path / "server-a"
    srv_a.mkdir()
    (srv_a / "server.properties").write_text(
        "server-port=25565\nmax-players=8\nonline-mode=true\n", encoding="utf-8"
    )
    srv_b = tmp_path / "server-b"
    srv_b.mkdir()
    (srv_b / "server.properties").write_text(
        "server-port=25572\nmax-players=12\nonline-mode=false\nenforce-secure-profile=true\n",
        encoding="utf-8",
    )

    prof_a = ServerProfile(
        profile_id="server-a",
        name="Server A",
        server_dir=str(srv_a),
        runner_mode="systemd_user",
        systemd_unit="server-a.service",
        port=25565,
    )
    prof_b = ServerProfile(
        profile_id="server-b",
        name="Server B",
        server_dir=str(srv_b),
        runner_mode="managed_process",
        systemd_unit="",
        port=25572,
    )

    pm = ProfileManager(profiles_path=tmp_path / "profiles.json")
    pm.add_profile(prof_a, set_active=True, persist=False)
    pm.add_profile(prof_b, set_active=False, persist=False)
    assert pm.save() is True

    settings_mgr = SettingsManager(config_path=tmp_path / "settings.json")
    window = MainWindow(
        settings_manager=settings_mgr,
        profile_manager=pm,
        auto_start=False,
    )

    # Sidebar exposes seeded legacy profile plus both added profiles and accessible controls
    assert window.sidebar.profile_combo.count() == 3
    assert window.sidebar.profile_combo.accessibleName()
    assert window.sidebar.import_profile_button.accessibleName()
    assert window.settings_page.tuning_secure_profile_check.accessibleName()

    # Seed active state from Server A
    window._server_active = True
    window._last_server_status = ServerStatus(unit_name="server-a.service", active_state="active")
    window.players_page.update_players(
        PlayerInventory(
            server_dir=str(srv_a),
            directory_exists=True,
            data_state=PlayerDataState.LIVE_VERIFIED,
            state_label="OK",
        )
    )
    window._update_control_buttons()
    assert window.overview_page.stop_button.isEnabled() is True

    # Switch to standalone Server B
    window._on_profile_selected("server-b")

    assert window._active_profile.profile_id == "server-b"
    assert window._server_dir == srv_b
    assert window._server_active is None
    assert window._last_server_status is None
    assert window.network_service._minecraft_port == 25572
    assert window.settings_page.tuning_max_players_spin.value() == 12
    assert window.settings_page.tuning_secure_profile_warning.isHidden() is False
    # Managed standalone profiles now support direct Start in Batch 4B
    assert window.overview_page.start_button.isEnabled() is True
    assert window.overview_page.stop_button.isEnabled() is False

    window.close()
