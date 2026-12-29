"""Immutable domain models and strict validators for universal server profiles."""

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
import re
from typing import Literal

from leoworld_control_center.models.runtime import JvmPreset, VALID_JVM_PRESETS

RunnerMode = Literal["systemd_user", "managed_process"]

VALID_RUNNER_MODES: tuple[str, ...] = ("systemd_user", "managed_process")

DEFAULT_MIN_RAM_MIB = 1024
DEFAULT_MAX_RAM_MIB = 4096
DEFAULT_JVM_PRESET: JvmPreset = "host_play_zgc"
DEFAULT_CPU_NICE = 5

DEFAULT_LEGACY_PROFILE_ID = "leoworld-26-4"
DEFAULT_LEGACY_UNIT = "leoworld-26.4.service"
DEFAULT_LEGACY_BACKUP_TIMER = "leoworld-backup.timer"
DEFAULT_LEGACY_BACKUP_SERVICE = "leoworld-backup.service"
DEFAULT_LEGACY_PORT = 25565

_SERVICE_UNIT_RE = re.compile(r"^[A-Za-z0-9@._-]+\.service$")
_TIMER_UNIT_RE = re.compile(r"^[A-Za-z0-9@._-]+\.timer$")
_PROFILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SLUG_CLEAN_RE = re.compile(r"[^A-Za-z0-9_-]+")


def validate_service_unit(unit: str, *, allow_empty: bool = True) -> str:
    """Validate a systemd .service unit name against flag injection and traversal."""
    text = (unit or "").strip()
    if not text:
        if allow_empty:
            return ""
        raise ValueError("Systemd service unit name cannot be empty.")
    if text.startswith("-"):
        raise ValueError(f"Systemd unit name cannot start with '-': {text!r}")
    if "/" in text or "\\" in text or ".." in text:
        raise ValueError(f"Systemd unit name contains disallowed path characters: {text!r}")
    if not _SERVICE_UNIT_RE.match(text):
        raise ValueError(
            f"Invalid systemd service unit name {text!r}; expected safe name ending in '.service'."
        )
    return text


def validate_timer_unit(unit: str, *, allow_empty: bool = True) -> str:
    """Validate a systemd .timer unit name against flag injection and traversal."""
    text = (unit or "").strip()
    if not text:
        if allow_empty:
            return ""
        raise ValueError("Systemd timer unit name cannot be empty.")
    if text.startswith("-"):
        raise ValueError(f"Systemd timer unit name cannot start with '-': {text!r}")
    if "/" in text or "\\" in text or ".." in text:
        raise ValueError(f"Systemd timer unit name contains disallowed path characters: {text!r}")
    if not _TIMER_UNIT_RE.match(text):
        raise ValueError(
            f"Invalid systemd timer unit name {text!r}; expected safe name ending in '.timer'."
        )
    return text


def validate_port(port: object) -> int:
    """Validate a TCP/UDP port integer in range 1..65535."""
    if isinstance(port, bool) or not isinstance(port, int):
        raise ValueError("Server port must be an integer between 1 and 65535.")
    if port < 1 or port > 65535:
        raise ValueError(f"Server port {port} is out of range (1-65535).")
    return port


def validate_profile_id(profile_id: str) -> str:
    text = (profile_id or "").strip()
    if not _PROFILE_ID_RE.match(text):
        raise ValueError(
            f"Invalid profile_id {profile_id!r}; use 1-64 alphanumeric, '_' or '-' characters."
        )
    return text


def slugify_profile_id(name: str, fallback: str = "server") -> str:
    """Generate a safe slug profile_id from a human-readable server name."""
    cleaned = _SLUG_CLEAN_RE.sub("-", (name or "").strip().lower()).strip("-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = fallback
    return cleaned[:64]


def validate_server_jar(jar: str) -> str:
    """Validate a relative server JAR path inside server_dir (no traversal/absolute paths)."""
    text = (jar or "").strip()
    if not text:
        return ""
    if "\x00" in text or "\n" in text or "\r" in text:
        raise ValueError("Server JAR path contains disallowed control characters.")
    if text.startswith("/") or text.startswith("\\") or "\\" in text:
        raise ValueError(f"Server JAR must be a relative path inside server_dir: {text!r}")
    parts = PurePosixPath(text).parts
    if any(part in ("..", "") for part in parts):
        raise ValueError(f"Server JAR path cannot contain '..' traversal: {text!r}")
    if not text.lower().endswith(".jar"):
        raise ValueError(f"Server JAR must end with '.jar': {text!r}")
    return str(PurePosixPath(text))


def validate_java_path(java_path: str) -> str:
    text = (java_path or "").strip()
    if not text:
        return ""
    if "\x00" in text or "\n" in text or "\r" in text:
        raise ValueError("Java binary path contains disallowed control characters.")
    if text.startswith("-"):
        raise ValueError(f"Java binary path cannot start with '-': {text!r}")
    return text


def validate_ram_bounds(min_ram_mib: object, max_ram_mib: object) -> tuple[int, int]:
    if isinstance(min_ram_mib, bool) or not isinstance(min_ram_mib, int):
        raise ValueError("min_ram_mib must be an integer between 512 and 32768.")
    if isinstance(max_ram_mib, bool) or not isinstance(max_ram_mib, int):
        raise ValueError("max_ram_mib must be an integer between 512 and 65536.")
    if min_ram_mib < 512 or min_ram_mib > 32768:
        raise ValueError(f"min_ram_mib {min_ram_mib} is out of range (512-32768).")
    if max_ram_mib < 512 or max_ram_mib > 65536:
        raise ValueError(f"max_ram_mib {max_ram_mib} is out of range (512-65536).")
    if max_ram_mib < min_ram_mib:
        raise ValueError("max_ram_mib must be greater than or equal to min_ram_mib.")
    return min_ram_mib, max_ram_mib


def validate_cpu_nice(cpu_nice: object) -> int:
    if isinstance(cpu_nice, bool) or not isinstance(cpu_nice, int):
        raise ValueError("cpu_nice must be an integer between 0 and 19.")
    if cpu_nice < 0 or cpu_nice > 19:
        raise ValueError(f"cpu_nice {cpu_nice} is out of range (0-19).")
    return cpu_nice


def validate_jvm_preset(preset: object) -> JvmPreset:
    if not isinstance(preset, str) or preset not in VALID_JVM_PRESETS:
        raise ValueError(f"jvm_preset must be one of {VALID_JVM_PRESETS}.")
    if preset == "aikar_g1gc":
        return "aikar_g1gc"
    if preset == "minimal":
        return "minimal"
    return "host_play_zgc"


@dataclass(frozen=True)
class ServerProfile:
    """Validated descriptor for a managed or inspected local Minecraft server."""

    profile_id: str
    name: str
    server_dir: str
    backup_dir: str = ""
    runner_mode: RunnerMode = "systemd_user"
    systemd_unit: str = ""
    backup_timer: str = ""
    backup_service: str = ""
    port: int = DEFAULT_LEGACY_PORT
    server_jar: str = ""
    java_path: str = ""
    min_ram_mib: int = DEFAULT_MIN_RAM_MIB
    max_ram_mib: int = DEFAULT_MAX_RAM_MIB
    jvm_preset: JvmPreset = DEFAULT_JVM_PRESET
    cpu_nice: int = DEFAULT_CPU_NICE
    minecraft_version: str = ""

    def __post_init__(self) -> None:
        validate_profile_id(self.profile_id)
        if not (self.name or "").strip():
            raise ValueError("Profile name cannot be empty.")
        if not (self.server_dir or "").strip():
            raise ValueError("Profile server_dir cannot be empty.")
        if self.runner_mode not in VALID_RUNNER_MODES:
            raise ValueError(f"Unsupported runner_mode: {self.runner_mode!r}")
        validate_service_unit(self.systemd_unit, allow_empty=True)
        validate_timer_unit(self.backup_timer, allow_empty=True)
        validate_service_unit(self.backup_service, allow_empty=True)
        validate_port(self.port)
        validate_server_jar(self.server_jar)
        validate_java_path(self.java_path)
        validate_ram_bounds(self.min_ram_mib, self.max_ram_mib)
        validate_jvm_preset(self.jvm_preset)
        validate_cpu_nice(self.cpu_nice)
        if "\x00" in (self.minecraft_version or "") or len(self.minecraft_version or "") > 32:
            raise ValueError("Invalid minecraft_version hint.")

    @property
    def is_systemd_managed(self) -> bool:
        return self.runner_mode == "systemd_user" and bool(self.systemd_unit)

    @property
    def is_process_managed(self) -> bool:
        return self.runner_mode == "managed_process"

    @classmethod
    def from_mapping(cls, raw: dict[str, object]) -> "ServerProfile":
        if not isinstance(raw, dict):
            raise ValueError("Profile entry must be a JSON object.")

        raw_id = raw.get("profile_id", "")
        raw_name = raw.get("name", "")
        raw_server_dir = raw.get("server_dir", "")
        raw_backup_dir = raw.get("backup_dir", "")
        raw_mode = raw.get("runner_mode", "systemd_user")
        raw_unit = raw.get("systemd_unit", "")
        raw_timer = raw.get("backup_timer", "")
        raw_backup_svc = raw.get("backup_service", "")
        raw_port = raw.get("port", DEFAULT_LEGACY_PORT)
        raw_jar = raw.get("server_jar", "")
        raw_java = raw.get("java_path", "")
        raw_min_ram = raw.get("min_ram_mib", DEFAULT_MIN_RAM_MIB)
        raw_max_ram = raw.get("max_ram_mib", DEFAULT_MAX_RAM_MIB)
        raw_preset = raw.get("jvm_preset", DEFAULT_JVM_PRESET)
        raw_nice = raw.get("cpu_nice", DEFAULT_CPU_NICE)
        raw_mc_ver = raw.get("minecraft_version", "")

        if not isinstance(raw_id, str):
            raise ValueError("profile_id must be a string.")
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("name must be a non-empty string.")
        if not isinstance(raw_server_dir, str) or not raw_server_dir.strip():
            raise ValueError("server_dir must be a non-empty string.")
        if not isinstance(raw_backup_dir, str):
            raise ValueError("backup_dir must be a string.")
        if not isinstance(raw_mode, str) or raw_mode not in VALID_RUNNER_MODES:
            raise ValueError(f"runner_mode must be one of {VALID_RUNNER_MODES}.")
        if not isinstance(raw_unit, str):
            raise ValueError("systemd_unit must be a string.")
        if not isinstance(raw_timer, str):
            raise ValueError("backup_timer must be a string.")
        if not isinstance(raw_backup_svc, str):
            raise ValueError("backup_service must be a string.")
        if not isinstance(raw_jar, str):
            raise ValueError("server_jar must be a string.")
        if not isinstance(raw_java, str):
            raise ValueError("java_path must be a string.")
        if not isinstance(raw_mc_ver, str):
            raise ValueError("minecraft_version must be a string.")

        min_ram, max_ram = validate_ram_bounds(raw_min_ram, raw_max_ram)
        preset = validate_jvm_preset(raw_preset)
        nice_val = validate_cpu_nice(raw_nice)

        mode: RunnerMode = (
            "managed_process" if raw_mode == "managed_process" else "systemd_user"
        )
        return cls(
            profile_id=validate_profile_id(raw_id),
            name=raw_name.strip(),
            server_dir=raw_server_dir.strip(),
            backup_dir=raw_backup_dir.strip(),
            runner_mode=mode,
            systemd_unit=validate_service_unit(raw_unit, allow_empty=True),
            backup_timer=validate_timer_unit(raw_timer, allow_empty=True),
            backup_service=validate_service_unit(raw_backup_svc, allow_empty=True),
            port=validate_port(raw_port),
            server_jar=validate_server_jar(raw_jar),
            java_path=validate_java_path(raw_java),
            min_ram_mib=min_ram,
            max_ram_mib=max_ram,
            jvm_preset=preset,
            cpu_nice=nice_val,
            minecraft_version=raw_mc_ver.strip(),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "profile_id": self.profile_id,
            "name": self.name,
            "server_dir": self.server_dir,
            "backup_dir": self.backup_dir,
            "runner_mode": self.runner_mode,
            "systemd_unit": self.systemd_unit,
            "backup_timer": self.backup_timer,
            "backup_service": self.backup_service,
            "port": self.port,
            "server_jar": self.server_jar,
            "java_path": self.java_path,
            "min_ram_mib": self.min_ram_mib,
            "max_ram_mib": self.max_ram_mib,
            "jvm_preset": self.jvm_preset,
            "cpu_nice": self.cpu_nice,
            "minecraft_version": self.minecraft_version,
        }


def default_legacy_profile() -> ServerProfile:
    """Return the backward-compatible default profile matching legacy single-server defaults."""
    return ServerProfile(
        profile_id=DEFAULT_LEGACY_PROFILE_ID,
        name="LeoWorld 26.4",
        server_dir=str(Path.home() / "Minecraft-Servers" / "LeoWorld-26.4"),
        backup_dir=str(Path.home() / "Minecraft-Server-Backups"),
        runner_mode="systemd_user",
        systemd_unit=DEFAULT_LEGACY_UNIT,
        backup_timer=DEFAULT_LEGACY_BACKUP_TIMER,
        backup_service=DEFAULT_LEGACY_BACKUP_SERVICE,
        port=DEFAULT_LEGACY_PORT,
    )


@dataclass(frozen=True)
class ServerDirInspection:
    """Read-only, filename-only summary produced when importing an existing server directory."""

    server_dir: str
    exists: bool
    has_server_properties: bool = False
    server_port: int | None = None
    online_mode: bool | None = None
    has_world: bool = False
    world_layout: str = "missing"
    loader_hint: str = "unknown"
    has_mods_dir: bool = False
    has_plugins_dir: bool = False
    suggested_name: str = ""
    error: str = ""
