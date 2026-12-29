"""Read-only filename-based GeyserMC crossplay detection."""

import os
from pathlib import Path
import stat

from leoworld_control_center.models.session import CrossplayStatus

DEFAULT_BEDROCK_UDP_PORT = 19132


def detect_geyser_crossplay(
    server_dir: Path,
    *,
    java_port: int = 25565,
    bedrock_udp_port: int = DEFAULT_BEDROCK_UDP_PORT,
) -> CrossplayStatus:
    """Detect GeyserMC JAR filenames under mods/ or plugins/ without opening any files."""
    base = Path(server_dir)
    found: list[str] = []

    try:
        base_st = os.lstat(base)
        if stat.S_ISLNK(base_st.st_mode) or not stat.S_ISDIR(base_st.st_mode):
            return CrossplayStatus(
                java_port=java_port,
                bedrock_udp_port=bedrock_udp_port,
            )
    except OSError:
        return CrossplayStatus(
            java_port=java_port,
            bedrock_udp_port=bedrock_udp_port,
        )

    for subdir_name in ("mods", "plugins"):
        sub = base / subdir_name
        try:
            sub_st = os.lstat(sub)
        except OSError:
            continue
        if stat.S_ISLNK(sub_st.st_mode) or not stat.S_ISDIR(sub_st.st_mode):
            continue
        try:
            with os.scandir(sub) as it:
                for entry in it:
                    name = entry.name
                    if "geyser" in name.lower() and name.lower().endswith(".jar"):
                        found.append(f"{subdir_name}/{name}")
        except OSError:
            continue

    found.sort()
    if found:
        return CrossplayStatus(
            geyser_detected=True,
            detected_files=tuple(found),
            java_port=java_port,
            bedrock_udp_port=bedrock_udp_port,
            note=(
                f"GeyserMC detected ({', '.join(found)}). "
                f"Java uses TCP {java_port}; mobile Bedrock uses UDP {bedrock_udp_port}. "
                "Note: tailscale serve --tcp only forwards TCP, so mobile Bedrock requires "
                "a direct Tailscale IP connection or a UDP-capable tunnel."
            ),
        )

    return CrossplayStatus(
        geyser_detected=False,
        java_port=java_port,
        bedrock_udp_port=bedrock_udp_port,
    )
