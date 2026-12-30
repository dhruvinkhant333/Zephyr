import json
import os
from pathlib import Path
import stat
import tempfile

from PySide6.QtCore import QObject, QStandardPaths, Signal

from zephyr.models.settings import AppSettings

CONFIG_DIR_NAME = "zephyr"
LEGACY_CONFIG_DIR_NAME = "leoworld-control-center"
_MAX_MIGRATE_FILE_BYTES = 5 * 1024 * 1024


def config_base_dir() -> Path:
    """Resolve the XDG/system base configuration directory."""
    config_dir = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericConfigLocation
    )
    if not config_dir:
        config_dir = os.environ.get("XDG_CONFIG_HOME", "")
    return Path(config_dir) if config_dir else (Path.home() / ".config")


def default_settings_path() -> Path:
    return config_base_dir() / CONFIG_DIR_NAME / "settings.json"


def migrate_legacy_config_file(
    filename: str,
    *,
    base_dir: Path | None = None,
) -> bool:
    """Non-destructively copy a JSON config file from legacy config dir into zephyr dir.

    Refuses symlinks for directories and files, enforces a bounded read, and never
    modifies or removes the legacy directory.
    """
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return False

    base = Path(base_dir) if base_dir is not None else config_base_dir()
    legacy_dir = base / LEGACY_CONFIG_DIR_NAME
    new_dir = base / CONFIG_DIR_NAME
    src = legacy_dir / filename
    dst = new_dir / filename

    if dst.exists() or dst.is_symlink():
        return False

    try:
        legacy_st = os.lstat(legacy_dir)
    except OSError:
        return False
    if stat.S_ISLNK(legacy_st.st_mode) or not stat.S_ISDIR(legacy_st.st_mode):
        return False

    try:
        src_st = os.lstat(src)
    except OSError:
        return False
    if stat.S_ISLNK(src_st.st_mode) or not stat.S_ISREG(src_st.st_mode):
        return False
    if src_st.st_size > _MAX_MIGRATE_FILE_BYTES:
        return False

    try:
        if new_dir.is_symlink():
            return False
        resolved_legacy = legacy_dir.resolve(strict=True)
        resolved_src = src.resolve(strict=True)
        resolved_src.relative_to(resolved_legacy)
        new_dir.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError):
        return False

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    tmp_path: Path | None = None
    try:
        fd = os.open(resolved_src, open_flags)
        try:
            fst = os.fstat(fd)
            if not stat.S_ISREG(fst.st_mode) or fst.st_size > _MAX_MIGRATE_FILE_BYTES:
                return False
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = os.read(fd, min(65536, _MAX_MIGRATE_FILE_BYTES + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > _MAX_MIGRATE_FILE_BYTES:
                    return False
        finally:
            os.close(fd)

        raw = b"".join(chunks)
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=new_dir,
            prefix=f".migrate-{filename}-",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dst)
        tmp_path = None
    except OSError:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return False
    return True


class SettingsManager(QObject):
    """Safe atomic local JSON persistence for non-sensitive application preferences."""

    settings_changed = Signal(object)

    def __init__(
        self,
        config_path: Path | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._uses_default_path = config_path is None
        self._config_path = Path(config_path) if config_path else default_settings_path()
        self._settings = AppSettings()

    @property
    def config_path(self) -> Path:
        return self._config_path

    @property
    def current(self) -> AppSettings:
        return self._settings

    def load(self) -> AppSettings:
        if self._uses_default_path and not self._config_path.exists():
            migrate_legacy_config_file("settings.json")

        if not self._config_path.exists():
            self._settings = AppSettings()
            return self._settings

        try:
            raw = json.loads(self._config_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._settings = AppSettings.from_mapping(raw)
            else:
                self._settings = AppSettings()
        except (OSError, ValueError):
            self._settings = AppSettings()

        return self._settings

    def save(self, settings: AppSettings) -> bool:
        validated = AppSettings.from_mapping(settings.to_dict())
        payload = json.dumps(validated.to_dict(), indent=2) + "\n"
        tmp_path: Path | None = None
        try:
            self._config_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._config_path.parent,
                prefix=".settings-",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self._config_path)
            tmp_path = None
        except OSError:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return False

        self._settings = validated
        self.settings_changed.emit(validated)
        return True

    def reset(self) -> AppSettings:
        defaults = AppSettings()
        self.save(defaults)
        return defaults
