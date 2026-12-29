"""Atomic server profile registry and safe read-only folder inspection."""

import json
import os
from pathlib import Path
import stat
import tempfile

from PySide6.QtCore import QObject, QStandardPaths, Signal

from leoworld_control_center.core.server_config import read_server_config
from leoworld_control_center.models.profile import (
    ServerDirInspection,
    ServerProfile,
    default_legacy_profile,
)


def default_profiles_path() -> Path:
    config_dir = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.GenericConfigLocation
    )
    if not config_dir:
        config_dir = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(config_dir) if config_dir else (Path.home() / ".config")
    return base / "leoworld-control-center" / "profiles.json"


def _is_regular_file_no_symlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode)


def _is_dir_no_symlink(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode)


def _list_filenames_safe(directory: Path) -> list[str]:
    if not _is_dir_no_symlink(directory):
        return []
    names: list[str] = []
    try:
        with os.scandir(directory) as it:
            for entry in it:
                names.append(entry.name)
    except OSError:
        return []
    return names


def inspect_server_directory(server_dir: Path) -> ServerDirInspection:
    """Safely inspect a candidate server directory without opening auth secret files."""
    base = Path(server_dir)
    suggested_name = base.name or "Minecraft Server"

    try:
        base_st = os.lstat(base)
    except FileNotFoundError:
        return ServerDirInspection(
            server_dir=str(base),
            exists=False,
            suggested_name=suggested_name,
            error="Directory does not exist.",
        )
    except OSError as exc:
        return ServerDirInspection(
            server_dir=str(base),
            exists=False,
            suggested_name=suggested_name,
            error=f"Unable to inspect directory: {exc}",
        )

    if stat.S_ISLNK(base_st.st_mode):
        return ServerDirInspection(
            server_dir=str(base),
            exists=False,
            suggested_name=suggested_name,
            error="Refusing to inspect a symlinked server directory.",
        )
    if not stat.S_ISDIR(base_st.st_mode):
        return ServerDirInspection(
            server_dir=str(base),
            exists=False,
            suggested_name=suggested_name,
            error="Selected path is not a directory.",
        )

    # Read allowlisted non-secret keys only (never touches offline-utils-auth.json).
    cfg = read_server_config(base)
    server_port: int | None = None
    if cfg.exists and cfg.server_port.strip().isdigit():
        parsed_port = int(cfg.server_port.strip())
        if 1 <= parsed_port <= 65535:
            server_port = parsed_port

    world_layout = "missing"
    has_world = False
    if _is_dir_no_symlink(base / "world") and _is_regular_file_no_symlink(
        base / "world" / "level.dat"
    ):
        has_world = True
        world_layout = "world/level.dat"
    elif _is_regular_file_no_symlink(base / "level.dat"):
        has_world = True
        world_layout = "level.dat"

    has_mods = _is_dir_no_symlink(base / "mods")
    has_plugins = _is_dir_no_symlink(base / "plugins")

    root_names = [n.lower() for n in _list_filenames_safe(base)]
    mod_names = [n.lower() for n in _list_filenames_safe(base / "mods")] if has_mods else []
    plugin_names = (
        [n.lower() for n in _list_filenames_safe(base / "plugins")] if has_plugins else []
    )

    loader_hint = "unknown"
    if (
        ".fabric" in root_names
        or any("fabric" in n and n.endswith(".jar") for n in root_names)
        or any("fabric" in n and n.endswith(".jar") for n in mod_names)
    ):
        loader_hint = "fabric"
    elif (
        any(("paper" in n or "purpur" in n) and n.endswith(".jar") for n in root_names)
        or any(n.endswith(".jar") for n in plugin_names)
    ):
        loader_hint = "paper"
    elif any(
        (n == "server.jar" or n.startswith("minecraft_server")) and n.endswith(".jar")
        for n in root_names
    ):
        loader_hint = "vanilla"

    return ServerDirInspection(
        server_dir=str(base),
        exists=True,
        has_server_properties=cfg.exists,
        server_port=server_port,
        online_mode=cfg.online_mode if cfg.exists else None,
        has_world=has_world,
        world_layout=world_layout,
        loader_hint=loader_hint,
        has_mods_dir=has_mods,
        has_plugins_dir=has_plugins,
        suggested_name=suggested_name,
    )


class ProfileManager(QObject):
    """Atomic local JSON registry for universal server profiles."""

    profiles_changed = Signal(object, str)

    def __init__(
        self,
        profiles_path: Path | None = None,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._profiles_path = (
            Path(profiles_path) if profiles_path is not None else default_profiles_path()
        )
        legacy = default_legacy_profile()
        self._profiles: list[ServerProfile] = [legacy]
        self._active_profile_id: str = legacy.profile_id

    @property
    def profiles_path(self) -> Path:
        return self._profiles_path

    @property
    def profiles(self) -> tuple[ServerProfile, ...]:
        return tuple(self._profiles)

    @property
    def active_profile_id(self) -> str:
        return self._active_profile_id

    @property
    def active_profile(self) -> ServerProfile:
        for profile in self._profiles:
            if profile.profile_id == self._active_profile_id:
                return profile
        return self._profiles[0]

    def get_profile(self, profile_id: str) -> ServerProfile | None:
        for profile in self._profiles:
            if profile.profile_id == profile_id:
                return profile
        return None

    def load(self) -> ServerProfile:
        """Load profiles.json, automatically seeding legacy default if absent or corrupt."""
        if not self._profiles_path.exists():
            legacy = default_legacy_profile()
            self._profiles = [legacy]
            self._active_profile_id = legacy.profile_id
            return legacy

        try:
            payload = json.loads(self._profiles_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            legacy = default_legacy_profile()
            self._profiles = [legacy]
            self._active_profile_id = legacy.profile_id
            return legacy

        if not isinstance(payload, dict):
            legacy = default_legacy_profile()
            self._profiles = [legacy]
            self._active_profile_id = legacy.profile_id
            return legacy

        loaded: list[ServerProfile] = []
        seen_ids: set[str] = set()
        for raw_item in payload.get("profiles") or []:
            if not isinstance(raw_item, dict):
                continue
            try:
                profile = ServerProfile.from_mapping(raw_item)
            except ValueError:
                continue
            if profile.profile_id in seen_ids:
                continue
            seen_ids.add(profile.profile_id)
            loaded.append(profile)

        if not loaded:
            legacy = default_legacy_profile()
            loaded = [legacy]

        self._profiles = loaded
        raw_active = payload.get("active_profile_id", "")
        if isinstance(raw_active, str) and any(
            p.profile_id == raw_active for p in loaded
        ):
            self._active_profile_id = raw_active
        else:
            self._active_profile_id = loaded[0].profile_id
        return self.active_profile

    def save(self) -> bool:
        """Persist profiles.json atomically via temp file + fsync + os.replace."""
        payload = {
            "version": 1,
            "active_profile_id": self._active_profile_id,
            "profiles": [p.to_dict() for p in self._profiles],
        }
        serialized = json.dumps(payload, indent=2) + "\n"
        tmp_path: Path | None = None
        try:
            self._profiles_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self._profiles_path.parent,
                prefix=".profiles-",
                suffix=".tmp",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(serialized)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self._profiles_path)
            tmp_path = None
        except OSError:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            return False

        self.profiles_changed.emit(self.profiles, self._active_profile_id)
        return True

    def add_profile(
        self,
        profile: ServerProfile,
        *,
        set_active: bool = True,
        persist: bool = True,
    ) -> bool:
        """Add or update a validated profile in the registry."""
        replaced = False
        for idx, existing in enumerate(self._profiles):
            if existing.profile_id == profile.profile_id:
                self._profiles[idx] = profile
                replaced = True
                break
        if not replaced:
            self._profiles.append(profile)
        if set_active:
            self._active_profile_id = profile.profile_id
        if persist:
            return self.save()
        self.profiles_changed.emit(self.profiles, self._active_profile_id)
        return True

    def remove_profile(
        self,
        profile_id: str,
        *,
        persist: bool = True,
    ) -> bool:
        """Remove a profile unless it is the last remaining profile."""
        if len(self._profiles) <= 1:
            return False
        kept = [p for p in self._profiles if p.profile_id != profile_id]
        if len(kept) == len(self._profiles):
            return False
        self._profiles = kept
        if self._active_profile_id == profile_id:
            self._active_profile_id = self._profiles[0].profile_id
        if persist:
            return self.save()
        self.profiles_changed.emit(self.profiles, self._active_profile_id)
        return True

    def set_active_profile(
        self,
        profile_id: str,
        *,
        persist: bool = True,
    ) -> bool:
        if not any(p.profile_id == profile_id for p in self._profiles):
            return False
        self._active_profile_id = profile_id
        if persist:
            return self.save()
        self.profiles_changed.emit(self.profiles, self._active_profile_id)
        return True
