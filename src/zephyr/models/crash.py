"""Immutable domain model for read-only Minecraft crash analysis."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CrashAnalysis:
    """Read-only, redacted diagnosis of server logs or crash reports."""

    code: str
    severity: str
    title: str
    plain_summary: str
    recommended_actions: tuple[str, ...] = ()
    source_file: str = ""
    matched_excerpt: str = ""
    found_issue: bool = False
