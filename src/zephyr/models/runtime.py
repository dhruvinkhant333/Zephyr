"""Immutable domain models for Java runtimes and JVM tuning presets."""

from dataclasses import dataclass
from typing import Literal

JvmPreset = Literal["host_play_zgc", "aikar_g1gc", "minimal"]

VALID_JVM_PRESETS: tuple[str, ...] = ("host_play_zgc", "aikar_g1gc", "minimal")


@dataclass(frozen=True)
class JavaRuntimeInfo:
    """Discovered local Java runtime metadata (read-only)."""

    path: str
    major_version: int | None
    raw_version: str = ""
    vendor: str = ""
    source: str = "system"

    @property
    def display_label(self) -> str:
        ver = f"Java {self.major_version}" if self.major_version is not None else "Java (unknown)"
        if self.vendor:
            return f"{ver} ({self.vendor}) — {self.path}"
        return f"{ver} — {self.path}"
