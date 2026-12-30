from datetime import datetime, timedelta
import json

from PySide6.QtWidgets import QApplication, QMessageBox

from zephyr.core.performance_history import (
    DEFAULT_STARTUP_GRACE_SECONDS,
    MAX_HISTORY_FILE_BYTES,
    PerformanceHistoryService,
    compute_instant_cpu_percent,
    normalize_cpu_percent,
    parse_performance_journal_lines,
)
from zephyr.core.profiles import ProfileManager
from zephyr.core.settings import SettingsManager
from zephyr.models.backup_status import BackupServiceStatus
from zephyr.models.performance import (
    OverloadSeverity,
    PerformanceSample,
    PerformanceThresholds,
)
from zephyr.models.profile import ServerProfile
from zephyr.models.server_status import (
    ServerProcessHealth,
    ServerStatus,
)
from zephyr.models.settings import AppSettings
from zephyr.ui.components.sparkline import TrendChartWidget
from zephyr.ui.main_window import MainWindow


class FakeClock:
    def __init__(self, start_mono: float = 100.0):
        self.mono = start_mono
        self.wall = datetime(2026, 12, 11, 22, 0, 0)

    def advance(self, seconds: float) -> None:
        self.mono += seconds
        self.wall += timedelta(seconds=seconds)

    def monotonic(self) -> float:
        return self.mono

    def now(self) -> datetime:
        return self.wall


def _active_status(
    pid: int = 1001,
    cpu_nsec: int = 10_000_000_000,
    mem_bytes: int = 1024 * 1024 * 1024,
    peak_bytes: int = 1200 * 1024 * 1024,
    n_restarts: int = 0,
) -> ServerStatus:
    return ServerStatus(
        active_state="active",
        sub_state="running",
        main_pid=str(pid),
        memory_current_bytes=mem_bytes,
        memory_peak_bytes=peak_bytes,
        cpu_usage_nsec=cpu_nsec,
        tasks_current=40,
        n_restarts=n_restarts,
    )


def _health(
    pid: int = 1001,
    ps_cpu: float = 5.0,
    rss_bytes: int = 1024 * 1024 * 1024,
    threads: int = 42,
    uptime: int = 300,
) -> ServerProcessHealth:
    return ServerProcessHealth(
        pid=pid,
        process_name="java",
        is_java=True,
        cpu_percent=ps_cpu,
        mem_percent=6.5,
        rss_bytes=rss_bytes,
        uptime_seconds=uptime,
        threads=threads,
        proc_state="Ssl",
        players_online=1,
        players_max=5,
        slp_available=True,
    )


def test_instant_cpu_uses_monotonic_interval_and_handles_boundaries():
    # First sample -> None
    assert compute_instant_cpu_percent(None, None, None, 10.0, 5_000_000_000, 100) is None
    # 5.0s elapsed, 2.5s CPU used -> 50.0%
    assert (
        compute_instant_cpu_percent(10.0, 5_000_000_000, 100, 15.0, 7_500_000_000, 100)
        == 50.0
    )
    # Interval too short (<= 0.25s) -> None
    assert (
        compute_instant_cpu_percent(10.0, 5_000_000_000, 100, 10.1, 5_100_000_000, 100)
        is None
    )
    # PID changed (restart) -> None
    assert (
        compute_instant_cpu_percent(10.0, 5_000_000_000, 100, 15.0, 1_000_000_000, 101)
        is None
    )
    # Counter decreased -> None
    assert (
        compute_instant_cpu_percent(10.0, 5_000_000_000, 100, 15.0, 4_000_000_000, 100)
        is None
    )


def test_sustained_overload_ignores_single_spike_deduplicates_and_recovers(tmp_path):
    clock = FakeClock()
    svc = PerformanceHistoryService(
        history_path=tmp_path / "perf.json",
        thresholds=PerformanceThresholds(
            cpu_warn_percent=80.0,
            cpu_crit_percent=95.0,
            mem_warn_mib=1800.0,
            mem_crit_mib=2200.0,
            sustained_samples=3,
            recovery_samples=2,
        ),
        clock=clock.monotonic,
        now_fn=clock.now,
        cpu_count=1,
    )
    alerts = []
    svc.incident_alert.connect(alerts.append)

    cpu_ns = 0
    # Baseline sample (no instant CPU yet)
    svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health(ps_cpu=4.0))

    # Single noisy spike at 90% (4.5s CPU in 5s) -> must NOT alert
    clock.advance(5.0)
    cpu_ns += 4_500_000_000
    snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())
    assert snap.latest_sample.instant_cpu_percent == 90.0
    assert snap.latest_sample.cumulative_cpu_seconds == 4.5
    assert snap.active_incidents == ()
    assert len(alerts) == 0

    # Drop back to 20% -> streak resets
    clock.advance(5.0)
    cpu_ns += 1_000_000_000
    svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())
    assert len(alerts) == 0

    # Sustained overload: 3 consecutive samples >= 80% (85%, 86%, 88%)
    for pct_ns in (4_250_000_000, 4_300_000_000, 4_400_000_000):
        clock.advance(5.0)
        cpu_ns += pct_ns
        snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())

    assert len(snap.active_incidents) == 1
    assert snap.overall_severity == OverloadSeverity.ELEVATED
    assert len(alerts) == 1
    assert alerts[0].severity == OverloadSeverity.ELEVATED

    # Continuing at same severity (87%) must NOT emit duplicate alerts
    clock.advance(5.0)
    cpu_ns += 4_350_000_000
    snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())
    assert len(snap.active_incidents) == 1
    assert snap.active_incidents[0].consecutive_samples == 4
    assert len(alerts) == 1

    # Escalating >= 95% emits escalation alert once
    clock.advance(5.0)
    cpu_ns += 5_000_000_000  # 100%
    snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())
    assert snap.overall_severity == OverloadSeverity.CRITICAL
    assert len(alerts) == 2
    assert alerts[1].severity == OverloadSeverity.CRITICAL

    # Hysteresis: 78% is below warn (80) but NOT below hysteresis (75) -> stays active
    clock.advance(5.0)
    cpu_ns += 3_900_000_000
    snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())
    assert snap.overall_severity == OverloadSeverity.CRITICAL

    # 2 consecutive samples below 75% (20%, 20%) -> recovers cleanly
    clock.advance(5.0)
    cpu_ns += 1_000_000_000
    snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())
    assert len(snap.active_incidents) == 1  # needs 2 recovery samples

    clock.advance(5.0)
    cpu_ns += 1_000_000_000
    snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health())
    assert snap.active_incidents == ()
    assert snap.overall_severity == OverloadSeverity.RECOVERED
    assert len(alerts) == 3
    assert alerts[2].severity == OverloadSeverity.RECOVERED


def test_bounded_history_persistence_and_corrupt_or_permission_errors(tmp_path):
    history_path = tmp_path / "perf.json"
    clock = FakeClock()
    svc = PerformanceHistoryService(
        history_path=history_path,
        max_samples=15,
        clock=clock.monotonic,
        now_fn=clock.now,
        cpu_count=1,
    )

    for idx in range(35):
        clock.advance(5.0)
        svc.record_observation(
            _active_status(cpu_nsec=idx * 500_000_000),
            _health(),
            persist=(idx == 34),
        )

    assert len(svc.current_snapshot().samples) == 15
    persisted = json.loads(history_path.read_text(encoding="utf-8"))
    assert len(persisted["samples"]) == 15

    # Reload into a new service instance
    reloaded = PerformanceHistoryService(history_path=history_path, max_samples=15)
    snap = reloaded.load()
    assert len(snap.samples) == 15
    assert snap.persistence_error == ""

    # Corrupt JSON handled gracefully
    history_path.write_text("{corrupt", encoding="utf-8")
    corrupt_svc = PerformanceHistoryService(history_path=history_path)
    corrupt_snap = corrupt_svc.load()
    assert corrupt_snap.samples == ()
    assert "malformed" in corrupt_snap.persistence_error.lower()

    # Oversized file refused safely
    history_path.write_text("x" * (MAX_HISTORY_FILE_BYTES + 10), encoding="utf-8")
    big_snap = PerformanceHistoryService(history_path=history_path).load()
    assert "size limit" in big_snap.persistence_error.lower()

    # Permission error on save/load never raises
    history_path.write_text("{}", encoding="utf-8")
    history_path.chmod(0)
    try:
        perm_svc = PerformanceHistoryService(history_path=history_path)
        perm_snap = perm_svc.load()
        assert perm_snap.persistence_error
    finally:
        history_path.chmod(0o644)

    ro_dir = tmp_path / "readonly"
    ro_dir.mkdir()
    ro_dir.chmod(0o555)
    try:
        ro_svc = PerformanceHistoryService(history_path=ro_dir / "nested" / "perf.json")
        assert ro_svc.save() is False
        assert ro_svc.current_snapshot().persistence_error
    finally:
        ro_dir.chmod(0o755)


def test_restart_backup_correlation_and_missing_metrics(tmp_path):
    clock = FakeClock()
    svc = PerformanceHistoryService(
        history_path=tmp_path / "perf.json",
        clock=clock.monotonic,
        now_fn=clock.now,
        cpu_count=1,
    )

    # Active PID 100
    svc.record_observation(
        _active_status(pid=100, cpu_nsec=1_000_000_000, n_restarts=0),
        _health(pid=100),
    )
    # Restarted to PID 200 with NRestarts=1
    clock.advance(5.0)
    svc.record_observation(
        _active_status(pid=200, cpu_nsec=500_000_000, n_restarts=1),
        _health(pid=200),
    )
    # Stopped during backup window
    clock.advance(5.0)
    stopped = ServerStatus(active_state="inactive", sub_state="dead", main_pid="0", n_restarts=1)
    backup_active = BackupServiceStatus(active_state="active", sub_state="running")
    snap = svc.record_observation(stopped, ServerProcessHealth(), backup_service=backup_active)

    event_types = [e.event_type for e in snap.events]
    assert "restarted" in event_types
    assert "n_restarts_incremented" in event_types
    assert "backup_window" in event_types
    assert "stopped" in event_types
    assert any("backup" in e.summary.lower() for e in snap.events)
    assert snap.overall_severity == OverloadSeverity.UNAVAILABLE
    assert snap.latest_sample.instant_cpu_percent is None

    # Active server with missing cgroup & ps metrics -> stays unavailable, never fabricated 0
    clock.advance(5.0)
    missing_metrics = ServerStatus(active_state="active", sub_state="running", main_pid="300")
    snap_missing = svc.record_observation(missing_metrics, ServerProcessHealth())
    assert snap_missing.latest_sample.instant_cpu_percent is None
    assert snap_missing.latest_sample.effective_memory_bytes is None
    assert snap_missing.overall_severity == OverloadSeverity.UNAVAILABLE


def test_performance_journal_parsing_and_settings_validation():
    warnings, paused = parse_performance_journal_lines([
        "[21:34:39] [Server thread/INFO]: Server empty for 60 seconds, pausing",
        "[21:35:00] [Server thread/WARN]: Can't keep up! Is the server overloaded? Running 2500ms or 50 ticks behind",
        "[21:35:01] [Server thread/INFO]: <Player> secret chat ignored",
    ])
    assert paused is True
    assert len(warnings) == 1
    assert "Can't keep up!" in warnings[0]
    assert "secret chat" not in repr(warnings)

    # Player join clears paused state
    _, paused_after = parse_performance_journal_lines([
        "[21:36:00] [Server thread/INFO]: System chat: PlayerOne joined the game"
    ])
    assert paused_after is False

    # Settings validation clamps crit >= warn and preserves valid fields
    cfg = AppSettings.from_mapping({
        "perf_cpu_warn_percent": 95,
        "perf_cpu_crit_percent": 80,
        "perf_mem_warn_mib": 3072,
        "perf_mem_crit_mib": 1536,
        "perf_sustained_samples": 5,
        "perf_history_max_samples": 720,
    })
    assert cfg.perf_cpu_crit_percent >= cfg.perf_cpu_warn_percent
    assert cfg.perf_mem_crit_mib >= cfg.perf_mem_warn_mib
    assert cfg.perf_sustained_samples == 5
    assert cfg.perf_history_max_samples == 720

    # Malformed sample mapping rejected cleanly
    assert PerformanceSample.from_mapping({"wall_timestamp": "", "active_state": "active"}) is None
    corrupt_sample = PerformanceSample.from_mapping({
        "wall_timestamp": "2026-12-11 22:00:00",
        "active_state": "active",
        "instant_cpu_percent": float("nan"),
        "pid": True,
    })
    assert corrupt_sample is not None
    assert corrupt_sample.instant_cpu_percent is None
    assert corrupt_sample.pid is None


def test_performance_ui_charts_and_window_integration(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    chart = TrendChartWidget(unit="%")
    chart.resize(320, 140)
    # Empty state & gap rendering must paint cleanly
    chart.set_series((10.0, None, 25.0, 90.0), warn_threshold=85.0, crit_threshold=95.0)
    assert not chart.grab().isNull()

    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
    )
    monkeypatch.setattr(window.server_diagnostics, "refresh", lambda **kwargs: True)

    clock = FakeClock()
    window.performance_service = PerformanceHistoryService(
        history_path=tmp_path / "perf.json",
        thresholds=PerformanceThresholds(cpu_warn_percent=80.0, cpu_crit_percent=95.0, sustained_samples=2),
        clock=clock.monotonic,
        now_fn=clock.now,
        parent=window,
        cpu_count=1,
    )
    window.performance_service.snapshot_received.connect(window.update_performance)

    # Simulate 3 active samples reaching sustained overload
    cpu_ns = 0
    for i in range(3):
        window.update_server({
            "ActiveState": "active",
            "SubState": "running",
            "MainPID": "500",
            "MemoryCurrent": str(1900 * 1024 * 1024),
            "MemoryPeak": str(2000 * 1024 * 1024),
            "CPUUsageNSec": str(cpu_ns),
            "NRestarts": "0",
        })
        window.update_server_health(_health(pid=500, ps_cpu=85.0, rss_bytes=1900 * 1024 * 1024))
        clock.advance(5.0)
        cpu_ns += 4_400_000_000  # 88%

    assert window.performance_page.overload_badge.text() == "Elevated Load"
    assert window.performance_page.overload_banner.isHidden() is False
    assert window.performance_page.incidents_table.rowCount() >= 1
    assert "ELEVATED" in window.overview_page.server_kv._values["load"].text()

    # Clear history confirmation test (Cancel keeps, Yes clears)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    window.performance_page.clear_button.click()
    assert window.performance_page.incidents_table.rowCount() == 0
    assert window.performance_page.overload_badge.text() == "Unavailable / Idle"

    # Navigate to Performance page (available in Advanced Mode)
    window.sidebar.advanced_mode_toggle.setChecked(True)
    btn = window.sidebar.button_for("performance")
    assert btn is not None
    btn.click()
    assert window.stack.currentWidget() is window.performance_page

    window.close()


def test_debounced_save_avoids_rewrite_every_5s_and_flushes_on_cleanup_and_clear(tmp_path):
    history_path = tmp_path / "performance_history.json"
    clock = FakeClock()
    svc = PerformanceHistoryService(
        history_path=history_path,
        flush_interval_seconds=60.0,
        clock=clock.monotonic,
        now_fn=clock.now,
        cpu_count=1,
    )

    save_calls = []
    orig_save = svc.save

    def spy_save():
        save_calls.append(clock.monotonic())
        return orig_save()

    svc.save = spy_save

    # First observation persists immediately (no prior flush timestamp)
    svc.record_observation(_active_status(cpu_nsec=1_000_000_000), _health(), persist=True)
    assert len(save_calls) == 1
    assert svc.is_dirty is False

    # Next 11 ticks at 5s intervals (t+5s .. t+55s) stay in memory only
    for i in range(1, 12):
        clock.advance(5.0)
        svc.record_observation(
            _active_status(cpu_nsec=(i + 1) * 1_000_000_000),
            _health(),
            persist=True,
        )
    assert len(save_calls) == 1
    assert svc.is_dirty is True

    # At t+60s, debounced flush fires once
    clock.advance(5.0)
    svc.record_observation(_active_status(cpu_nsec=13_000_000_000), _health(), persist=True)
    assert len(save_calls) == 2
    assert svc.is_dirty is False

    # Add an unflushed observation, then verify cleanup() guarantees flush
    clock.advance(5.0)
    svc.record_observation(_active_status(cpu_nsec=14_000_000_000), _health(), persist=True)
    assert len(save_calls) == 2
    assert svc.is_dirty is True
    assert svc.cleanup(persist=True) is True
    assert len(save_calls) == 3
    assert svc.is_dirty is False

    # cleanup() when clean performs no redundant write
    assert svc.cleanup(persist=True) is False
    assert len(save_calls) == 3

    # clear_history(persist=True) always flushes immediately even inside debounce window
    clock.advance(5.0)
    svc.clear_history(persist=True)
    assert len(save_calls) == 4
    assert svc.is_dirty is False
    persisted = json.loads(history_path.read_text(encoding="utf-8"))
    assert persisted["samples"] == []

    # Loading an existing file anchors debounce timer so the very next 5s poll doesn't rewrite
    reloaded = PerformanceHistoryService(
        history_path=history_path,
        flush_interval_seconds=60.0,
        clock=clock.monotonic,
        now_fn=clock.now,
        cpu_count=1,
    )
    reloaded.load()
    reload_saves = []
    orig_reload_save = reloaded.save
    reloaded.save = lambda: (reload_saves.append(clock.monotonic()), orig_reload_save())[1]
    clock.advance(5.0)
    reloaded.record_observation(_active_status(), _health(), persist=True)
    assert reload_saves == []
    assert reloaded.is_dirty is True


def test_multicore_normalization_and_startup_grace_prevent_false_critical(tmp_path):
    assert normalize_cpu_percent(None, 16) is None
    assert normalize_cpu_percent(150.0, 16) == 9.4
    assert normalize_cpu_percent(1030.1, 16) == 64.4
    assert normalize_cpu_percent(85.0, 1) == 85.0

    clock = FakeClock()
    svc = PerformanceHistoryService(
        history_path=tmp_path / "perf-mc.json",
        thresholds=PerformanceThresholds(
            cpu_warn_percent=85.0,
            cpu_crit_percent=95.0,
            sustained_samples=2,
            recovery_samples=2,
        ),
        clock=clock.monotonic,
        now_fn=clock.now,
        cpu_count=16,
        startup_grace_seconds=DEFAULT_STARTUP_GRACE_SECONDS,
    )
    alerts = []
    svc.incident_alert.connect(alerts.append)

    cpu_ns = 0
    # 1. Baseline at uptime 5s
    svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health(uptime=5))

    # 2. Startup spike: 1030% raw (and even 1550% raw -> 96.9% host) while uptime < 30s
    for uptime_s, delta_ns in (
        (10, 51_500_000_000),  # 1030.0% raw / 64.4% host
        (15, 77_500_000_000),  # 1550.0% raw / 96.9% host
        (20, 77_500_000_000),  # 1550.0% raw / 96.9% host
    ):
        clock.advance(5.0)
        cpu_ns += delta_ns
        snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health(uptime=uptime_s))
        assert snap.startup_grace_active is True
        assert snap.active_incidents == ()
        assert alerts == []
        # Raw sample is still recorded honestly for chart/history
        assert snap.latest_sample is not None and snap.latest_sample.instant_cpu_percent is not None
        assert "warm-up" in snap.overall_summary.lower()

    # 3. After warm-up, moderate multi-core usage (~150% raw on 16 cores = 9.4% host) -> NO alert
    for uptime_s in (35, 40, 45):
        clock.advance(5.0)
        cpu_ns += 7_500_000_000  # 150% raw
        snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health(uptime=uptime_s))
        assert snap.startup_grace_active is False
        assert snap.active_incidents == ()
        assert snap.overall_severity == OverloadSeverity.NORMAL
        assert alerts == []

    # 4. After warm-up, genuinely sustained host-wide overload (1400% raw = 87.5% host) -> ELEVATED
    for uptime_s in (50, 55):
        clock.advance(5.0)
        cpu_ns += 70_000_000_000  # 1400% raw -> 87.5% host
        snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health(uptime=uptime_s))
    assert snap.overall_severity == OverloadSeverity.ELEVATED
    assert len(alerts) == 1
    assert "of 16 cores" in alerts[0].summary
    assert "1400.0%" in alerts[0].summary

    # Escalate to CRITICAL (1560% raw = 97.5% host)
    clock.advance(5.0)
    cpu_ns += 78_000_000_000
    snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health(uptime=60))
    assert snap.overall_severity == OverloadSeverity.CRITICAL
    assert len(alerts) == 2
    assert alerts[1].severity == OverloadSeverity.CRITICAL

    # Recover cleanly after 2 low samples
    for uptime_s in (65, 70):
        clock.advance(5.0)
        cpu_ns += 5_000_000_000  # 100% raw -> 6.2% host
        snap = svc.record_observation(_active_status(cpu_nsec=cpu_ns), _health(uptime=uptime_s))
    assert snap.overall_severity == OverloadSeverity.RECOVERED
    assert snap.active_incidents == ()
    assert len(alerts) == 3


def test_managed_process_labels_on_performance_page_and_sidebar_tooltip(tmp_path):
    _app = QApplication.instance() or QApplication([])
    srv = tmp_path / "managed-srv"
    srv.mkdir()
    managed = ServerProfile(
        profile_id="m-labels",
        name="Managed Labels",
        server_dir=str(srv),
        runner_mode="managed_process",
    )
    systemd_prof = ServerProfile(
        profile_id="s-labels",
        name="Systemd Labels",
        server_dir=str(srv),
        runner_mode="systemd_user",
        systemd_unit="minecraft-server.service",
    )
    pm = ProfileManager(profiles_path=tmp_path / "profiles.json")
    pm.add_profile(managed, set_active=True, persist=False)
    pm.add_profile(systemd_prof, set_active=False, persist=False)
    pm.save()

    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        profile_manager=pm,
        auto_start=False,
    )
    try:
        # managed_process mode
        assert "systemd" not in window.performance_page.header.subtitle_label.text().lower()
        assert window.performance_page.thresholds_kv._key_labels["journal"].text() == "Console Tick Warnings"
        console_btn = window.sidebar.button_for("console")
        assert console_btn is not None
        assert console_btn.toolTip() == "Managed process output viewer (Alt+4)"

        # Switch to systemd_user mode
        window._apply_active_profile(systemd_prof)
        assert "systemd" in window.performance_page.header.subtitle_label.text().lower()
        assert window.performance_page.thresholds_kv._key_labels["journal"].text() == "Journal Tick Warnings"
        assert console_btn.toolTip() == "Read-only systemd journal viewer (Alt+4)"
    finally:
        window.close()
