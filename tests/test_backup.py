from pathlib import Path

from PySide6.QtWidgets import QApplication

from zephyr.core.backup import (
    BackupService,
    compute_backup_health,
    discover_backup_entries,
    parse_backup_journal,
    parse_backup_timestamp,
    parse_du_output,
)
from zephyr.core.process import AsyncCommandRunner, format_bytes
from zephyr.models.backup_status import (
    BackupEntry,
    BackupInventory,
    BackupServiceStatus,
    BackupTimerStatus,
)


def test_parse_backup_timestamp_standard():
    display, sort_ts = parse_backup_timestamp("20261211-154228", 0.0)
    assert display == "2026-12-11 15:42:28"
    assert sort_ts > 0


def test_parse_backup_timestamp_prefixed():
    display, sort_ts = parse_backup_timestamp(
        "MinecraftServer-20261211-151655", 0.0
    )
    assert display == "2026-12-11 15:16:55"
    assert sort_ts > 0


def test_parse_backup_timestamp_falls_back_to_mtime():
    display, sort_ts = parse_backup_timestamp("world-original-safe", 1700000000.0)
    assert sort_ts == 1700000000.0
    assert display != "—"


def test_parse_du_output():
    raw = (
        "2363494400\t/backups/automated/daily/20261211-154228\n"
        "badline\n"
        "notanumber\t/backups/foo\n"
        "13735526400\t/backups/\n"
    )
    parsed = parse_du_output(raw)
    assert parsed == {
        "/backups/automated/daily/20261211-154228": 2363494400,
        "/backups": 13735526400,
    }


def test_discover_backup_entries_ignores_hidden_and_reads_structure(tmp_path):
    daily = tmp_path / "automated" / "daily" / "20261211-154228"
    (daily / "server" / "world").mkdir(parents=True)
    (daily / "server" / "world" / "level.dat").write_bytes(b"fake")

    partial = tmp_path / "automated" / "daily" / ".20261211-160000.partial"
    partial.mkdir(parents=True)

    weekly = tmp_path / "automated" / "weekly" / "20261207-040000"
    (weekly / "server" / "world").mkdir(parents=True)
    (weekly / "server" / "world" / "level.dat").write_bytes(b"fake")

    manual = tmp_path / "world-original-safe"
    manual.mkdir()
    (manual / "level.dat").write_bytes(b"fake")

    sizes = {
        str(daily): 1024,
        str(weekly): 2048,
        str(manual): 512,
    }
    entries = discover_backup_entries(tmp_path, sizes)

    names = [e.name for e in entries]
    assert ".20261211-160000.partial" not in names
    assert len(entries) == 3

    by_name = {e.name: e for e in entries}
    assert by_name["20261211-154228"].category == "Daily"
    assert by_name["20261211-154228"].size_bytes == 1024
    assert by_name["20261211-154228"].has_world_level is True

    assert by_name["20261207-040000"].category == "Weekly"
    assert by_name["20261207-040000"].size_bytes == 2048

    assert by_name["world-original-safe"].category == "Manual"
    assert by_name["world-original-safe"].has_world_level is True


def test_backup_service_missing_root_reports_cleanly(tmp_path, qapp):
    missing = tmp_path / "does-not-exist"
    script = tmp_path / "minecraft-backup"
    service = BackupService(backup_root=missing, script_path=script)

    received: list[BackupInventory] = []
    service.inventory_received.connect(received.append)

    assert service.refresh_inventory() is True
    qapp.processEvents()

    assert len(received) == 1
    inv = received[0]
    assert inv.root_exists is False
    assert inv.script_exists is False
    assert inv.entries == ()
    assert "does not exist" in inv.error


def test_backup_models_from_properties():
    timer = BackupTimerStatus.from_properties(
        {
            "ActiveState": "active",
            "SubState": "waiting",
            "NextElapseUSecRealtime": "Sat 2026-12-12 04:07:23 IST",
        }
    )
    assert timer.active_state == "active"
    assert timer.sub_state == "waiting"
    assert "04:07:23" in timer.next_elapse

    svc = BackupServiceStatus.from_properties(
        {
            "ActiveState": "inactive",
            "SubState": "dead",
            "InactiveEnterTimestamp": "Fri 2026-12-11 15:45:23 IST",
            "Result": "success",
            "ExecMainStatus": "0",
        }
    )
    assert svc.last_execution == "Fri 2026-12-11 15:45:23 IST"
    assert svc.result == "success"


def test_async_command_runner_rejects_disallowed_program():
    runner = AsyncCommandRunner()
    captured = []

    started = runner.run("rm", ["-rf", "/"], captured.append)
    assert started is False
    assert len(captured) == 1
    assert captured[0].succeeded is False
    assert "not in the allowlist" in captured[0].stderr


def test_async_command_runner_cleans_up_on_failed_start(tmp_path, monkeypatch, qapp):
    from PySide6.QtCore import QEventLoop, QTimer

    monkeypatch.setenv("PATH", str(tmp_path))
    runner = AsyncCommandRunner()
    captured = []
    loop = QEventLoop()

    def done(res):
        captured.append(res)
        loop.quit()

    assert runner.run("df", ["-h"], done) is True
    QTimer.singleShot(3000, loop.quit)
    loop.exec()

    assert len(captured) == 1
    assert captured[0].succeeded is False
    assert runner._processes == []
    assert runner.has_running_processes is False

    runner.deleteLater()
    qapp.processEvents()


def test_format_bytes():
    assert format_bytes(None) == "—"
    assert format_bytes(-1) == "—"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1024) == "1.00 KiB"
    assert format_bytes(1024 ** 3) == "1.00 GiB"


def test_parse_backup_journal_and_compute_health():
    journal = (
        "2026-12-11T15:45:22+05:30 mc-host systemd[2150]: Starting minecraft-backup.service - Create verified LeoWorld backup...\n"
        "2026-12-11T15:45:23+05:30 mc-host minecraft-backup[93917]: ===== BACKUP SUCCESS =====\n"
        "2026-12-11T15:45:23+05:30 mc-host minecraft-backup[93956]: 2.3G        /srv/minecraft/backups/automated/daily/20261211-154523/server\n"
        "2026-12-11T15:45:23+05:30 mc-host systemd[2150]: Finished minecraft-backup.service - Create verified LeoWorld backup.\n"
    )
    runs = parse_backup_journal(journal)
    assert len(runs) == 1
    assert runs[0].status == "Success"
    assert runs[0].reported_size == "2.3G"

    entries = [
        BackupEntry(
            name="20261211-154523",
            category="Daily",
            path="/tmp/d2",
            timestamp_display="2026-12-11 15:45:23",
            sort_timestamp=200.0,
            size_bytes=2200,
            has_world_level=True,
        ),
        BackupEntry(
            name="20261211-154228",
            category="Daily",
            path="/tmp/d1",
            timestamp_display="2026-12-11 15:42:28",
            sort_timestamp=100.0,
            size_bytes=2000,
            has_world_level=True,
        ),
    ]
    healthy = compute_backup_health(entries, True, 50 * 1024 ** 3, runs)
    assert healthy.health_state == "Healthy"
    assert healthy.daily_count == 2
    assert healthy.average_size_bytes == 2100
    assert "+10.0%" in healthy.size_trend_text

    low_disk = compute_backup_health(entries, False, 1 * 1024 ** 3, runs)
    assert low_disk.health_state == "Attention Needed"
    assert "script missing" in low_disk.summary_text.lower()
    assert "low free disk space" in low_disk.summary_text.lower()


def test_backup_service_uses_single_root_du_depth_3_for_snapshot_sizes(tmp_path, monkeypatch, qapp):
    from PySide6.QtCore import QProcess
    from zephyr.core.process import CommandResult

    daily1 = tmp_path / "automated" / "daily" / "20261211-154228"
    daily2 = tmp_path / "automated" / "daily" / "20261212-154228"
    weekly1 = tmp_path / "automated" / "weekly" / "20261207-040000"
    for p in (daily1, daily2, weekly1):
        (p / "server" / "world").mkdir(parents=True)
        (p / "server" / "world" / "level.dat").write_bytes(b"ok")

    script = tmp_path / "minecraft-backup"
    script.write_text("#!/bin/sh\n", encoding="utf-8")

    service = BackupService(backup_root=tmp_path, script_path=script)
    captured_cmds = []
    received = []
    service.inventory_received.connect(received.append)

    def fake_run(program, args, callback, timeout_ms=15000):
        captured_cmds.append((program, list(args)))
        if program == "du":
            stdout = (
                f"1000\t{daily1}\n"
                f"1200\t{daily2}\n"
                f"900\t{weekly1}\n"
                f"3100\t{tmp_path}\n"
            )
        else:
            stdout = ""
        callback(
            CommandResult(
                program=program,
                args=tuple(args),
                exit_code=0,
                exit_status=QProcess.ExitStatus.NormalExit,
                stdout=stdout,
                stderr="",
            )
        )
        return True

    monkeypatch.setattr(service._runner, "run", fake_run)
    assert service.refresh_inventory() is True

    du_cmds = [cmd for cmd in captured_cmds if cmd[0] == "du"]
    assert du_cmds == [("du", ["-d", "3", "-B1", str(tmp_path)])]
    assert len(received) == 1
    inv = received[0]
    assert inv.total_size_bytes == 3100
    by_name = {e.name: e for e in inv.entries}
    assert by_name["20261211-154228"].size_bytes == 1000
    assert by_name["20261212-154228"].size_bytes == 1200
    assert by_name["20261207-040000"].size_bytes == 900
    assert "+20.0%" in inv.health.size_trend_text


def test_compute_backup_health_standalone_vs_systemd_script_requirement():
    entries = [
        BackupEntry(
            name="20261230-040000",
            category="Manual",
            path="/tmp/snap1",
            timestamp_display="2026-12-30 04:00:00",
            sort_timestamp=300.0,
            size_bytes=4096,
            has_world_level=True,
        )
    ]

    standalone = compute_backup_health(
        entries,
        script_exists=False,
        available_bytes=50 * 1024 ** 3,
        runs=(),
        require_script=False,
    )
    assert standalone.health_state == "Healthy"
    assert "backup script missing" not in standalone.summary_text.lower()
    assert "standalone" in standalone.summary_text.lower()

    systemd = compute_backup_health(
        entries,
        script_exists=False,
        available_bytes=50 * 1024 ** 3,
        runs=(),
        require_script=True,
    )
    assert systemd.health_state == "Attention Needed"
    assert "backup script missing" in systemd.summary_text.lower()


def test_backup_service_managed_vs_systemd_missing_script(tmp_path, monkeypatch, qapp):
    from PySide6.QtCore import QProcess
    from zephyr.core.process import CommandResult

    snap = tmp_path / "20261230-040000"
    (snap / "world").mkdir(parents=True)
    (snap / "world" / "level.dat").write_bytes(b"ok")
    missing_script = tmp_path / "does-not-exist-backup"

    def _fake_du_runner(service):
        def fake_run(program, args, callback, timeout_ms=15000):
            stdout = f"2048\t{snap}\n2048\t{tmp_path}\n" if program == "du" else ""
            callback(
                CommandResult(
                    program=program,
                    args=tuple(args),
                    exit_code=0,
                    exit_status=QProcess.ExitStatus.NormalExit,
                    stdout=stdout,
                    stderr="",
                )
            )
            return True

        monkeypatch.setattr(service._runner, "run", fake_run)

    # managed_process / no external backup unit -> no false-positive script error.
    standalone_svc = BackupService(
        backup_root=tmp_path,
        script_path=missing_script,
        backup_service="",
    )
    _fake_du_runner(standalone_svc)
    standalone_received: list[BackupInventory] = []
    standalone_svc.inventory_received.connect(standalone_received.append)
    assert standalone_svc.uses_external_script is False
    assert standalone_svc.refresh_inventory() is True
    assert len(standalone_received) == 1
    s_inv = standalone_received[0]
    assert s_inv.script_path == ""
    assert s_inv.script_exists is False
    assert s_inv.health is not None
    assert "backup script missing" not in s_inv.health.summary_text.lower()
    assert s_inv.health.health_state != "Attention Needed"

    # systemd_user with configured backup unit -> genuinely missing script still flagged.
    systemd_svc = BackupService(
        backup_root=tmp_path,
        script_path=missing_script,
        backup_service="minecraft-backup.service",
    )
    _fake_du_runner(systemd_svc)
    systemd_received: list[BackupInventory] = []
    systemd_svc.inventory_received.connect(systemd_received.append)
    assert systemd_svc.uses_external_script is True
    assert systemd_svc.refresh_inventory() is True
    assert len(systemd_received) == 1
    u_inv = systemd_received[0]
    assert u_inv.script_path == str(missing_script)
    assert u_inv.script_exists is False
    assert u_inv.health is not None
    assert u_inv.health.health_state == "Attention Needed"
    assert "backup script missing" in u_inv.health.summary_text.lower()


def test_backup_pages_render_standalone_mode_without_missing_script_text(qapp, tmp_path):
    from zephyr.ui.pages.backups_page import BackupsPage
    from zephyr.ui.pages.overview_page import OverviewPage

    bp = BackupsPage()
    bp.set_backup_mode(standalone=True, retention_count=7)
    bp.update_inventory(
        BackupInventory(
            backup_root=str(tmp_path),
            script_path="",
            script_exists=False,
            root_exists=True,
            entries=(),
            health=compute_backup_health((), False, 50 * 1024 ** 3, (), require_script=False),
        )
    )
    assert "Not required" in bp.service_kv._values["script"].text()
    assert "Missing" not in bp.service_kv._values["script"].text()
    assert bp.health_badge.text() == "Warning"
    assert "script missing" not in bp.health_banner.label.text().lower()

    op = OverviewPage()
    op.set_backup_mode(standalone=True)
    op.update_backup_timer(BackupTimerStatus(active_state="unknown", sub_state="unknown"))
    assert op.backup_badge.text() == "Standalone"
    assert "Built-in" in op.backup_kv._values["timer"].text()
