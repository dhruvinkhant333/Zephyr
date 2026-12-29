"""Tests for session automation, trigger_backup, crossplay detection, and settings."""

import os

from PySide6.QtCore import QProcess

from leoworld_control_center.core.crossplay import detect_geyser_crossplay
from leoworld_control_center.core.process import CommandResult
from leoworld_control_center.core.session_automation import (
    INHIBIT_ARGS,
    BackupOnStopCoordinator,
    EmptyServerTracker,
    KeepAwakeGuard,
)
from leoworld_control_center.core.systemd import BACKUP_SERVICE, SystemdClient
from leoworld_control_center.models.session import KeepAwakeState
from leoworld_control_center.models.settings import AppSettings


def test_keep_awake_guard_lifecycle_missing_binary_and_cleanup(monkeypatch):
    # 1. Missing binary degrades gracefully to UNAVAILABLE
    guard_missing = KeepAwakeGuard(which_fn=lambda _name: None)
    st = guard_missing.sync_state(enabled=True, session_active=True)
    assert st.state == KeepAwakeState.UNAVAILABLE
    assert guard_missing.is_holding is False

    # 2. Fake QProcess verifies exact shell=False args and clean release/cleanup
    created = []

    class _FakeSig:
        def __init__(self):
            self._cbs = []

        def connect(self, cb):
            self._cbs.append(cb)

    class _FakeProc:
        def __init__(self, _parent=None):
            self.finished = _FakeSig()
            self.errorOccurred = _FakeSig()
            self.started_with = None
            self.terminated = False
            self._state = QProcess.ProcessState.NotRunning
            created.append(self)

        def state(self):
            return self._state

        def start(self, program, args):
            self.started_with = (program, list(args))
            self._state = QProcess.ProcessState.Running

        def terminate(self):
            self.terminated = True
            self._state = QProcess.ProcessState.NotRunning

        def waitForFinished(self, _ms):
            return True

        def kill(self):
            self._state = QProcess.ProcessState.NotRunning

        def deleteLater(self):
            pass

    monkeypatch.setattr(
        "leoworld_control_center.core.session_automation.QProcess",
        type(
            "QProcessProxy",
            (),
            {
                "__new__": staticmethod(lambda _cls, parent=None: _FakeProc(parent)),
                "ProcessState": QProcess.ProcessState,
                "ExitStatus": QProcess.ExitStatus,
                "ProcessError": QProcess.ProcessError,
            },
        ),
    )

    guard = KeepAwakeGuard(which_fn=lambda _name: "/usr/bin/systemd-inhibit")
    st_active = guard.sync_state(enabled=True, session_active=True)
    assert st_active.state == KeepAwakeState.ACTIVE
    assert guard.is_holding is True
    assert len(created) == 1
    assert created[0].started_with == ("/usr/bin/systemd-inhibit", list(INHIBIT_ARGS))

    # Re-syncing while active does not spawn duplicate inhibit process
    guard.sync_state(enabled=True, session_active=True)
    assert len(created) == 1

    # Stopping server releases lock immediately
    st_idle = guard.sync_state(enabled=True, session_active=False)
    assert st_idle.state == KeepAwakeState.INACTIVE
    assert created[0].terminated is True
    assert guard.is_holding is False

    # Re-acquire and verify cleanup() releases
    guard.sync_state(enabled=True, session_active=True)
    assert len(created) == 2
    guard.cleanup()
    assert created[1].terminated is True
    assert guard.is_holding is False


def test_empty_server_tracker_countdown_reset_and_single_expiry():
    clock = [100.0]
    tracker = EmptyServerTracker(clock=lambda: clock[0])

    # Disabled threshold -> inactive
    c0 = tracker.update(server_active=True, slp_available=True, players_online=0, threshold_minutes=0)
    assert c0.active is False

    # Start counting when active + SLP verified + 0 players
    c1 = tracker.update(server_active=True, slp_available=True, players_online=0, threshold_minutes=15)
    assert c1.active is True
    assert c1.remaining_seconds == 900
    assert c1.expired is False

    # Advance 5 minutes
    clock[0] += 300.0
    c2 = tracker.update(server_active=True, slp_available=True, players_online=0, threshold_minutes=15)
    assert c2.active is True
    assert c2.remaining_seconds == 600

    # Player joins -> resets immediately
    c_join = tracker.update(server_active=True, slp_available=True, players_online=1, threshold_minutes=15)
    assert c_join.active is False

    # Empty again -> full 15m countdown restarts
    c_empty = tracker.update(server_active=True, slp_available=True, players_online=0, threshold_minutes=15)
    assert c_empty.remaining_seconds == 900

    # SLP unavailable -> resets immediately
    c_noslp = tracker.update(server_active=True, slp_available=False, players_online=0, threshold_minutes=15)
    assert c_noslp.active is False

    # Count to expiry once -> does not re-trigger on subsequent polls
    tracker.update(server_active=True, slp_available=True, players_online=0, threshold_minutes=15)
    clock[0] += 900.0
    c_exp = tracker.update(server_active=True, slp_available=True, players_online=0, threshold_minutes=15)
    assert c_exp.expired is True
    c_after = tracker.update(server_active=True, slp_available=True, players_online=0, threshold_minutes=15)
    assert c_after.expired is False


def test_backup_on_stop_coordinator_requires_inactive_and_port_free():
    coord = BackupOnStopCoordinator()
    assert coord.should_trigger(enabled=True, server_active_state="inactive", port_listening=False) is False

    coord.arm()
    # Still active or port still bound -> wait
    assert coord.should_trigger(enabled=True, server_active_state="deactivating", port_listening=True) is False
    assert coord.should_trigger(enabled=True, server_active_state="inactive", port_listening=True) is False
    assert coord.should_trigger(enabled=True, server_active_state="inactive", port_listening=None) is False
    assert coord.is_armed is True

    # Verified inactive AND port free -> trigger exactly once
    assert coord.should_trigger(enabled=True, server_active_state="inactive", port_listening=False) is True
    assert coord.is_armed is False
    assert coord.should_trigger(enabled=True, server_active_state="inactive", port_listening=False) is False

    # Disabling cancels armed state
    coord.arm()
    assert coord.should_trigger(enabled=False, server_active_state="inactive", port_listening=False) is False
    assert coord.is_armed is False


def test_systemd_trigger_backup_uses_allowlisted_unit_and_rejects_concurrent(monkeypatch):
    client = SystemdClient()
    captured = []
    emitted = []
    client.backup_triggered.connect(lambda ok, msg: emitted.append((ok, msg)))

    def fake_run(program, args, callback, timeout_ms=15000):
        captured.append((program, args, callback))
        return True

    monkeypatch.setattr(client._runner, "run", fake_run)

    assert client.trigger_backup() is True
    assert len(captured) == 1
    assert captured[0][0] == "systemctl"
    assert captured[0][1] == ["--user", "start", BACKUP_SERVICE]

    # Concurrent trigger rejected
    assert client.trigger_backup() is False

    # Complete triggers signal and clears in-flight latch
    captured[0][2](
        CommandResult(
            program="systemctl",
            args=tuple(captured[0][1]),
            exit_code=0,
            exit_status=QProcess.ExitStatus.NormalExit,
            stdout="",
            stderr="",
        )
    )
    assert emitted == [(True, f"Triggered {BACKUP_SERVICE}.")]
    assert client.trigger_backup() is True


def test_detect_geyser_crossplay_filenames_and_symlink_safety(tmp_path):
    # Empty server dir
    empty = detect_geyser_crossplay(tmp_path)
    assert empty.geyser_detected is False

    # Detected in mods/ without reading contents
    mods = tmp_path / "mods"
    mods.mkdir()
    geyser_jar = mods / "Geyser-Fabric-26.4.jar"
    geyser_jar.write_bytes(b"")  # filename-only check
    cp = detect_geyser_crossplay(tmp_path, java_port=25565, bedrock_udp_port=19132)
    assert cp.geyser_detected is True
    assert cp.detected_files == ("mods/Geyser-Fabric-26.4.jar",)
    assert "TCP 25565" in cp.note
    assert "UDP 19132" in cp.note
    assert "tailscale serve --tcp" in cp.note

    # Symlinked plugins/ directory is ignored safely
    outside = tmp_path / "outside_plugins"
    outside.mkdir()
    (outside / "Geyser-Spigot.jar").write_bytes(b"")
    server2 = tmp_path / "server2"
    server2.mkdir()
    os.symlink(outside, server2 / "plugins")
    cp_sym = detect_geyser_crossplay(server2)
    assert cp_sym.geyser_detected is False


def test_session_automation_settings_backward_compat_and_validation():
    legacy = AppSettings.from_mapping({"theme": "obsidian"})
    assert legacy.keep_awake_during_session is True
    assert legacy.auto_stop_empty_minutes == 0
    assert legacy.backup_on_stop_enabled is False

    custom = AppSettings.from_mapping({
        "keep_awake_during_session": False,
        "auto_stop_empty_minutes": 30,
        "backup_on_stop_enabled": True,
    })
    assert custom.keep_awake_during_session is False
    assert custom.auto_stop_empty_minutes == 30
    assert custom.backup_on_stop_enabled is True
    assert custom.to_dict()["auto_stop_empty_minutes"] == 30

    bad = AppSettings.from_mapping({
        "keep_awake_during_session": "yes",
        "auto_stop_empty_minutes": 17,
        "backup_on_stop_enabled": 1,
    })
    assert bad.keep_awake_during_session is True
    assert bad.auto_stop_empty_minutes == 0
    assert bad.backup_on_stop_enabled is False
