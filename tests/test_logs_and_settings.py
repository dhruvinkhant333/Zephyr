from PySide6.QtCore import QProcess, QStandardPaths
from PySide6.QtWidgets import QApplication

from zephyr.core.logs import (
    MAX_LOG_LIMIT,
    JournalLogClient,
    clamp_log_limit,
    split_log_lines,
)
from zephyr.core.settings import (
    SettingsManager,
    default_settings_path,
)
from zephyr.models.settings import AppSettings
from zephyr.ui.main_window import MainWindow
from zephyr.ui.pages.console_page import ConsolePage


def test_split_log_lines_handles_partial_chunks():
    lines1, rem1 = split_log_lines("", "line one\nline ")
    assert lines1 == ["line one"]
    assert rem1 == "line "

    lines2, rem2 = split_log_lines(rem1, "two\nline three\n")
    assert lines2 == ["line two", "line three"]
    assert rem2 == ""


def test_clamp_log_limit():
    assert clamp_log_limit(0) == 1
    assert clamp_log_limit(500) == 500
    assert clamp_log_limit(999999) == MAX_LOG_LIMIT


def test_console_page_pause_search_and_clear():
    _app = QApplication.instance() or QApplication([])
    page = ConsolePage(max_lines=100)

    page.set_history(["[INFO] Server starting", "[INFO] Done!", "[WARN] Lag spike"])
    assert len(page.buffered_lines) == 3

    page.search_input.setText("warn")
    assert page.log_output.toPlainText() == "[WARN] Lag spike"

    page.search_input.setText("")
    assert "Server starting" in page.log_output.toPlainText()

    page.set_paused(True)
    page.append_lines(["[INFO] Player joined"])
    assert len(page.buffered_lines) == 3

    page.set_paused(False)
    assert len(page.buffered_lines) == 4
    assert "Player joined" in page.log_output.toPlainText()

    page.clear_view()
    assert page.buffered_lines == []
    assert page.log_output.toPlainText() == ""


def test_settings_persistence_roundtrip_and_recovery(tmp_path):
    cfg = tmp_path / "settings.json"
    manager = SettingsManager(config_path=cfg)

    defaults = manager.load()
    assert defaults == AppSettings()

    custom = AppSettings(
        theme="slate",
        refresh_interval_seconds=15,
        log_history_lines=1000,
        log_auto_follow=False,
        log_wrap_lines=True,
    )
    assert manager.save(custom) is True

    reloaded = SettingsManager(config_path=cfg).load()
    assert reloaded == custom

    # Invalid values fall back safely
    cfg.write_text(
        '{"theme": "neon", "refresh_interval_seconds": 999, "log_history_lines": "bad"}',
        encoding="utf-8",
    )
    recovered = SettingsManager(config_path=cfg).load()
    assert recovered == AppSettings()

    # Corrupt JSON falls back safely
    cfg.write_text("{corrupt", encoding="utf-8")
    assert SettingsManager(config_path=cfg).load() == AppSettings()

    # Atomic save leaves no temporary files behind
    assert list(tmp_path.glob(".settings-*.tmp")) == []


def test_default_settings_path_uses_xdg_config_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(
        QStandardPaths,
        "writableLocation",
        lambda _loc: str(tmp_path),
    )
    path = default_settings_path()
    assert path == tmp_path / "zephyr" / "settings.json"


def test_legacy_config_migration_copies_nondestructively_and_refuses_symlinks(
    tmp_path, monkeypatch
):
    from zephyr.core.profiles import ProfileManager
    from zephyr.core.settings import migrate_legacy_config_file

    monkeypatch.setattr(
        QStandardPaths,
        "writableLocation",
        lambda _loc: str(tmp_path),
    )

    legacy_dir = tmp_path / "leoworld-control-center"
    legacy_dir.mkdir()
    legacy_settings = legacy_dir / "settings.json"
    legacy_settings.write_text(
        '{"theme": "slate", "ui_mode": "advanced", "auto_wake_enabled": true}\n',
        encoding="utf-8",
    )
    legacy_profiles = legacy_dir / "profiles.json"
    legacy_profiles.write_text(
        '{"version": 1, "active_profile_id": "custom-1", "profiles": ['
        '{"profile_id": "custom-1", "name": "My Server", "server_dir": "/tmp/srv", '
        '"runner_mode": "systemd_user", "systemd_unit": "my-custom-mc.service"}]}\n',
        encoding="utf-8",
    )

    # Default load migrates both files non-destructively.
    loaded_settings = SettingsManager().load()
    assert loaded_settings.theme == "slate"
    assert loaded_settings.ui_mode == "advanced"
    assert loaded_settings.auto_wake_enabled is True
    assert (tmp_path / "zephyr" / "settings.json").is_file()
    assert legacy_settings.is_file()

    loaded_profile = ProfileManager().load()
    assert loaded_profile.profile_id == "custom-1"
    assert loaded_profile.systemd_unit == "my-custom-mc.service"
    assert (tmp_path / "zephyr" / "profiles.json").is_file()
    assert legacy_profiles.is_file()

    # Existing destination file is never overwritten.
    (tmp_path / "zephyr" / "settings.json").write_text('{"theme": "obsidian"}\n', encoding="utf-8")
    assert migrate_legacy_config_file("settings.json", base_dir=tmp_path) is False
    assert SettingsManager().load().theme == "obsidian"

    # Symlinked legacy directory is refused cleanly.
    sym_base = tmp_path / "sym_base"
    sym_base.mkdir()
    real_legacy = tmp_path / "real_legacy"
    real_legacy.mkdir()
    (real_legacy / "settings.json").write_text('{"theme": "slate"}\n', encoding="utf-8")
    (sym_base / "leoworld-control-center").symlink_to(real_legacy)
    assert migrate_legacy_config_file("settings.json", base_dir=sym_base) is False
    assert not (sym_base / "zephyr" / "settings.json").exists()

    # Symlinked source file inside real legacy dir is refused cleanly.
    file_sym_base = tmp_path / "file_sym_base"
    (file_sym_base / "leoworld-control-center").mkdir(parents=True)
    (file_sym_base / "leoworld-control-center" / "settings.json").symlink_to(
        real_legacy / "settings.json"
    )
    assert migrate_legacy_config_file("settings.json", base_dir=file_sym_base) is False
    assert not (file_sym_base / "zephyr" / "settings.json").exists()


def test_repeated_navigation_and_follow_do_not_duplicate_processes(
    tmp_path, monkeypatch
):
    client = JournalLogClient()
    fake_proc = type(
        "FakeProc",
        (),
        {"state": lambda self: QProcess.ProcessState.Running},
    )()
    client._follow_process = fake_proc
    assert client.is_following is True
    assert client.start_follow() is True
    assert client._follow_process is fake_proc
    client._follow_process = None

    window = MainWindow(
        settings_manager=SettingsManager(config_path=tmp_path / "settings.json"),
        auto_start=False,
    )
    follow_calls = []
    history_calls = []
    monkeypatch.setattr(
        window.logs,
        "fetch_history",
        lambda limit=500: history_calls.append(limit) or True,
    )
    monkeypatch.setattr(
        window.logs,
        "start_follow",
        lambda initial_lines=0: follow_calls.append(initial_lines) or True,
    )

    window.sidebar.advanced_mode_toggle.setChecked(True)
    window.navigate_to("console")
    window.navigate_to("overview")
    window.navigate_to("console")

    assert len(history_calls) == 1
    assert len(follow_calls) == 1
    window.close()


def test_redact_sensitive_text_shared_helper():
    from zephyr.core.process import redact_sensitive_text

    sample = (
        "line1 /login alice s3cr3tPass\n"
        "line2 /changepass old1 new2 | bearer abc.def.ghi\n"
        "line3 tskey-auth-xyz123 passphrase=my secret phrase, ok\n"
        "line4 api_key=key123 config/offline-utils-auth.json\n"
    )
    # Without filename redaction, auth filename remains while creds are redacted
    no_fname = redact_sensitive_text(sample, include_auth_filenames=False)
    for secret in ("s3cr3tPass", "old1", "new2", "abc.def.ghi", "tskey-auth-xyz123", "my secret phrase", "key123"):
        assert secret not in no_fname
    assert "offline-utils-auth.json" in no_fname
    assert no_fname.count("\n") == sample.count("\n")

    # With filename redaction and collapsed whitespace
    with_fname = redact_sensitive_text(
        sample, include_auth_filenames=True, collapse_whitespace=True, max_length=120
    )
    assert "offline-utils-auth.json" not in with_fname
    assert "\n" not in with_fname
    assert len(with_fname) <= 120


def test_journal_log_client_redacts_history_and_follow_output(monkeypatch):
    from PySide6.QtCore import QCoreApplication
    from zephyr.core.process import CommandResult

    _app = QCoreApplication.instance() or QCoreApplication([])
    client = JournalLogClient()
    history = []
    streamed = []
    errors = []
    client.history_loaded.connect(history.append)
    client.lines_received.connect(streamed.append)
    client.error_occurred.connect(errors.append)

    def fake_run(program, args, callback, timeout_ms=15000):
        callback(
            CommandResult(
                program=program,
                args=tuple(args),
                exit_code=0,
                exit_status=QProcess.ExitStatus.NormalExit,
                stdout=(
                    "2026-12-12 [INFO] Player issued /login secretPass99\n"
                    "2026-12-12 [INFO] Reading offline-utils-auth.json token=tok987\n"
                ),
                stderr="",
            )
        )
        return True

    monkeypatch.setattr(client._runner, "run", fake_run)
    assert client.fetch_history(limit=50) is True
    assert len(history) == 1
    joined_hist = "\n".join(history[0])
    assert "secretPass99" not in joined_hist
    assert "offline-utils-auth.json" not in joined_hist
    assert "tok987" not in joined_hist
    assert "[redacted]" in joined_hist

    # Drive follow stdout and trailing buffer redaction via a synthetic QProcess
    class _FakeSig:
        def __init__(self):
            self._cbs = []

        def connect(self, cb):
            self._cbs.append(cb)

        def emit(self, *args):
            for cb in list(self._cbs):
                cb(*args)

    class _FakeFollowProc:
        def __init__(self, _parent=None):
            self.readyReadStandardOutput = _FakeSig()
            self.finished = _FakeSig()
            self.errorOccurred = _FakeSig()
            self._stdout = b""
            self._stderr = b""
            self._state = QProcess.ProcessState.NotRunning

        def state(self):
            return self._state

        def start(self, _prog, _args):
            self._state = QProcess.ProcessState.Running

        def readAllStandardOutput(self):
            data = self._stdout
            self._stdout = b""
            return data

        def readAllStandardError(self):
            return self._stderr

        def deleteLater(self):
            pass

    monkeypatch.setattr(
        "zephyr.core.logs.QProcess",
        type(
            "QProcessProxy",
            (),
            {
                "__new__": staticmethod(lambda _cls, parent=None: _FakeFollowProc(parent)),
                "ProcessState": QProcess.ProcessState,
                "ExitStatus": QProcess.ExitStatus,
                "ProcessError": QProcess.ProcessError,
            },
        ),
    )

    assert client.start_follow(0) is True
    proc = client._follow_process
    proc._stdout = b"2026-12-12 [INFO] /register p1 p2\n2026-12-12 [INFO] tskey-live-secret"
    proc.readyReadStandardOutput.emit()
    proc._state = QProcess.ProcessState.NotRunning
    proc.finished.emit(0, QProcess.ExitStatus.NormalExit)

    all_streamed = "\n".join(line for batch in streamed for line in batch)
    assert "p1" not in all_streamed
    assert "p2" not in all_streamed
    assert "tskey-live-secret" not in all_streamed
    assert "[redacted]" in all_streamed
    assert errors == []
