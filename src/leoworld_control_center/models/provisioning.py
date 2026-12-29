"""Immutable domain models for server creation, verified downloads, and curated Modrinth add-ons."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from leoworld_control_center.models.profile import (
    validate_cpu_nice,
    validate_jvm_preset,
    validate_port,
    validate_ram_bounds,
)
from leoworld_control_center.models.runtime import JvmPreset

ServerEngine = Literal["paper", "fabric", "vanilla"]
VALID_SERVER_ENGINES: tuple[str, ...] = ("paper", "fabric", "vanilla")

AddonCategory = Literal["performance", "crossplay", "offline_safety"]
VALID_ADDON_CATEGORIES: tuple[str, ...] = ("performance", "crossplay", "offline_safety")

VALID_HARDWARE_PRESETS: tuple[str, ...] = ("laptop_host_play", "dedicated_high_spec")


@dataclass(frozen=True)
class DownloadArtifact:
    """Verified remote artifact metadata with expected digest."""

    url: str
    filename: str
    sha256: str = ""
    sha512: str = ""
    sha1: str = ""
    size_bytes: int | None = None
    source_label: str = ""
    required_java_major: int | None = None

    def expected_digest(self) -> tuple[str, str]:
        """Return (algorithm, hex_digest) preferring strongest available hash."""
        if self.sha512.strip():
            return "sha512", self.sha512.strip().lower()
        if self.sha256.strip():
            return "sha256", self.sha256.strip().lower()
        if self.sha1.strip():
            return "sha1", self.sha1.strip().lower()
        return "", ""


@dataclass(frozen=True)
class CreateServerRequest:
    """Validated request parameters for creating a new local managed Minecraft server."""

    name: str
    target_dir: str
    engine: ServerEngine
    minecraft_version: str
    port: int = 25565
    hardware_profile: str = "laptop_host_play"
    min_ram_mib: int = 1024
    max_ram_mib: int = 4096
    jvm_preset: JvmPreset = "host_play_zgc"
    cpu_nice: int = 5
    offline_mode: bool = False
    eula_accepted: bool = False
    auto_download_java: bool = True
    backup_dir: str = ""

    def __post_init__(self) -> None:
        if not (self.name or "").strip():
            raise ValueError("Server name cannot be empty.")
        raw_dir = (self.target_dir or "").strip()
        if not raw_dir or "\x00" in raw_dir:
            raise ValueError("Destination folder must be a valid path.")
        if self.engine not in VALID_SERVER_ENGINES:
            raise ValueError(f"Unsupported server engine: {self.engine!r}")
        if not (self.minecraft_version or "").strip():
            raise ValueError("Minecraft version cannot be empty.")
        if any(ch in self.minecraft_version for ch in ("/", "\\", "..", "\x00")):
            raise ValueError("Invalid Minecraft version string.")
        validate_port(self.port)
        if self.hardware_profile not in VALID_HARDWARE_PRESETS:
            raise ValueError(f"Unsupported hardware_profile: {self.hardware_profile!r}")
        validate_ram_bounds(self.min_ram_mib, self.max_ram_mib)
        validate_jvm_preset(self.jvm_preset)
        validate_cpu_nice(self.cpu_nice)
        if self.eula_accepted is not True:
            raise ValueError(
                "You must explicitly accept the Minecraft EULA before creating a server."
            )

        target = Path(raw_dir)
        if target.is_symlink():
            raise ValueError("Refusing to create a server inside a symlinked directory.")
        if target.exists():
            if not target.is_dir():
                raise ValueError("Destination path already exists and is not a directory.")
            if any(target.iterdir()):
                raise ValueError(
                    "Destination directory is not empty. Choose a new empty folder."
                )


@dataclass(frozen=True)
class CuratedAddonSpec:
    """Allowlisted curated Modrinth add-on metadata for Host+Play servers."""

    slug: str
    display_name: str
    category: AddonCategory
    supported_loaders: tuple[str, ...]
    description: str
    match_prefixes: tuple[str, ...]


@dataclass(frozen=True)
class InstalledAddonStatus:
    """Combined read-only installation and Modrinth compatibility status for an add-on."""

    spec: CuratedAddonSpec
    installed_filename: str = ""
    available_version: str = ""
    compatible: bool = False
    note: str = ""
    artifact: DownloadArtifact | None = None

    @property
    def is_installed(self) -> bool:
        return bool(self.installed_filename)
