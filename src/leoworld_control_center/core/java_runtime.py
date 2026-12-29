"""Read-only Java runtime discovery, server JAR detection, and JVM flag builder."""

from collections.abc import Callable, Sequence
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess

from leoworld_control_center.models.profile import ServerProfile
from leoworld_control_center.models.runtime import JavaRuntimeInfo

_VERSION_LINE_RE = re.compile(
    r'(?im)(?:openjdk|java)\s+version\s+"([^"]+)"'
)
_FALLBACK_VERSION_RE = re.compile(r'(?im)\bversion\s+"([^"]+)"')
_MC_MODERN_RE = re.compile(r"^(2[6-9]|[3-9]\d)\.(\d+)")
_MC_LEGACY_RE = re.compile(r"^1\.(\d+)(?:\.(\d+))?")
_INSTALLER_RE = re.compile(r"installer", re.IGNORECASE)

_AIKAR_COMMON_FLAGS: tuple[str, ...] = (
    "-XX:+UseG1GC",
    "-XX:+ParallelRefProcEnabled",
    "-XX:MaxGCPauseMillis=200",
    "-XX:+UnlockExperimentalVMOptions",
    "-XX:+DisableExplicitGC",
    "-XX:G1NewSizePercent=30",
    "-XX:G1MaxNewSizePercent=40",
    "-XX:G1HeapRegionSize=8M",
    "-XX:G1ReservePercent=20",
    "-XX:G1HeapWastePercent=5",
    "-XX:G1MixedGCCountTarget=4",
    "-XX:InitiatingHeapOccupancyPercent=15",
    "-XX:G1MixedGCLiveThresholdPercent=90",
    "-XX:G1RSetUpdatingPauseTimePercent=5",
    "-XX:SurvivorRatio=32",
    "-XX:+PerfDisableSharedMem",
    "-XX:MaxTenuringThreshold=1",
)

_SAFE_G1GC_FALLBACK_FLAGS: tuple[str, ...] = (
    "-XX:+UseG1GC",
    "-XX:+ParallelRefProcEnabled",
    "-XX:MaxGCPauseMillis=200",
    "-XX:+DisableExplicitGC",
)

VersionRunner = Callable[[str], str]


def parse_java_version_output(text: str) -> tuple[int | None, str, str]:
    """Parse `java -version` output into (major_version, raw_version, vendor)."""
    raw = text or ""
    match = _VERSION_LINE_RE.search(raw) or _FALLBACK_VERSION_RE.search(raw)
    if not match:
        return None, "", ""

    version_str = match.group(1).strip()
    major: int | None = None
    if version_str.startswith("1."):
        parts = version_str.split(".")
        if len(parts) >= 2 and parts[1].isdigit():
            major = int(parts[1])
    else:
        head = re.split(r"[._+-]", version_str, maxsplit=1)[0]
        if head.isdigit():
            major = int(head)

    low = raw.lower()
    vendor = ""
    if "temurin" in low or "adoptium" in low:
        vendor = "Temurin"
    elif "graalvm" in low or "graal" in low:
        vendor = "GraalVM"
    elif "corretto" in low:
        vendor = "Corretto"
    elif "zulu" in low or "azul" in low:
        vendor = "Zulu"
    elif "openjdk" in low:
        vendor = "OpenJDK"
    elif "java(tm)" in low or "oracle" in low:
        vendor = "Oracle"

    return major, version_str, vendor


def required_java_major(mc_version: str) -> int | None:
    """Return minimum Java major version required for a Minecraft version string."""
    text = (mc_version or "").strip()
    if not text:
        return None

    modern = _MC_MODERN_RE.match(text)
    if modern:
        year = int(modern.group(1))
        drop = int(modern.group(2))
        if year > 26 or (year == 26 and drop >= 1):
            return 25
        return None

    legacy = _MC_LEGACY_RE.match(text)
    if legacy:
        minor = int(legacy.group(1))
        patch = int(legacy.group(2)) if legacy.group(2) is not None else 0
        if minor >= 21:
            return 21
        if minor == 20:
            return 21 if patch >= 5 else 17
        if minor >= 18:
            return 17
        if minor == 17:
            return 16
        return 8

    return None


def _default_version_runner(java_path: str) -> str:
    try:
        proc = subprocess.run(
            [java_path, "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (proc.stderr or "") + "\n" + (proc.stdout or "")


def _iter_default_candidates(
    configured_java_path: str = "",
) -> list[tuple[str, str]]:
    candidates: list[tuple[str, str]] = []
    if configured_java_path.strip():
        candidates.append((configured_java_path.strip(), "configured"))

    zephyr_dir = Path.home() / ".local" / "share" / "zephyr" / "runtimes"
    if zephyr_dir.is_dir():
        for bin_java in sorted(zephyr_dir.glob("*/bin/java")):
            candidates.append((str(bin_java), "zephyr"))

    jvm_dir = Path("/usr/lib/jvm")
    if jvm_dir.is_dir():
        for bin_java in sorted(jvm_dir.glob("*/bin/java")):
            candidates.append((str(bin_java), "system_jvm"))

    which_java = shutil.which("java")
    if which_java:
        candidates.append((which_java, "path"))

    return candidates


def _is_executable_file(path: Path) -> bool:
    try:
        st = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and os.access(path, os.X_OK)


def discover_java_runtimes(
    configured_java_path: str = "",
    *,
    candidate_paths: Sequence[tuple[str, str]] | None = None,
    version_runner: VersionRunner | None = None,
) -> tuple[JavaRuntimeInfo, ...]:
    """Discover local Java runtimes and deduplicate them by resolved path."""
    raw_candidates = (
        list(candidate_paths)
        if candidate_paths is not None
        else _iter_default_candidates(configured_java_path)
    )
    runner = version_runner or _default_version_runner

    seen_real: set[str] = set()
    found: list[JavaRuntimeInfo] = []

    for raw_path, source in raw_candidates:
        text = (raw_path or "").strip()
        if not text:
            continue
        p = Path(text)
        if not _is_executable_file(p):
            continue
        try:
            real_key = os.path.realpath(p)
        except OSError:
            real_key = text
        if real_key in seen_real:
            continue
        seen_real.add(real_key)

        out = runner(str(p))
        major, raw_ver, vendor = parse_java_version_output(out)
        if major is None and not raw_ver:
            continue
        found.append(
            JavaRuntimeInfo(
                path=str(p),
                major_version=major,
                raw_version=raw_ver,
                vendor=vendor,
                source=source,
            )
        )

    found.sort(
        key=lambda r: (
            0 if r.source == "configured" else 1,
            -(r.major_version or 0),
            r.path,
        )
    )
    return tuple(found)


def select_java_runtime(
    runtimes: Sequence[JavaRuntimeInfo],
    *,
    mc_version: str = "",
    configured_path: str = "",
) -> JavaRuntimeInfo | None:
    """Pick the best runtime matching explicit path or Minecraft version requirements."""
    if not runtimes:
        return None

    cfg = (configured_path or "").strip()
    if cfg:
        try:
            cfg_real = os.path.realpath(cfg)
        except OSError:
            cfg_real = cfg
        for rt in runtimes:
            try:
                rt_real = os.path.realpath(rt.path)
            except OSError:
                rt_real = rt.path
            if rt.path == cfg or rt_real == cfg_real:
                return rt

    req = required_java_major(mc_version)
    if req is not None:
        compatible = [r for r in runtimes if (r.major_version or 0) >= req]
        if compatible:
            # Prefer exact match first, otherwise newest compatible
            exact = [r for r in compatible if r.major_version == req]
            if exact:
                return exact[0]
            return max(compatible, key=lambda r: r.major_version or 0)

    return max(runtimes, key=lambda r: r.major_version or 0)


def describe_jvm_args(
    profile: ServerProfile,
    java_major: int | None,
) -> tuple[list[str], str]:
    """Build JVM flags and return an honest human-readable note explaining the preset."""
    mem_args = [f"-Xms{profile.min_ram_mib}M", f"-Xmx{profile.max_ram_mib}M"]

    if profile.jvm_preset == "minimal":
        return mem_args, "Minimal heap bounds only."

    if profile.jvm_preset == "aikar_g1gc":
        return [*mem_args, *_AIKAR_COMMON_FLAGS], (
            "Aikar G1GC flags optimized for consistent tick pacing."
        )

    # host_play_zgc (default)
    if java_major is None or java_major < 21:
        reason = (
            f"Java {java_major} detected (< 21)"
            if java_major is not None
            else "Java version unknown"
        )
        return [*mem_args, *_SAFE_G1GC_FALLBACK_FLAGS], (
            f"{reason}; using safe G1GC fallback instead of generational ZGC."
        )

    flags = [*mem_args, "-XX:+UseZGC"]
    if java_major in (21, 22):
        flags.append("-XX:+ZGenerational")

    soft_note = ""
    if profile.max_ram_mib >= 2048:
        soft_mib = max(profile.min_ram_mib, int(round(profile.max_ram_mib * 0.80)))
        flags.append(f"-XX:SoftMaxHeapSize={soft_mib}M")
        soft_note = f" (SoftMaxHeapSize={soft_mib}M)"

    gen_label = "generational ZGC" if java_major >= 23 else "ZGC + ZGenerational"
    return flags, f"Host+Play {gen_label}{soft_note} returns unused RAM to the OS."


def build_jvm_args(
    profile: ServerProfile,
    java_major: int | None,
) -> list[str]:
    """Build validated JVM arguments for the profile's selected preset and Java version."""
    args, _note = describe_jvm_args(profile, java_major)
    return args


def _jar_priority(filename: str) -> tuple[int, str]:
    low = filename.lower()
    if low == "fabric-server-launch.jar":
        return (0, low)
    if low.startswith("paper-") or low == "paper.jar":
        return (1, low)
    if low.startswith("purpur-") or low == "purpur.jar":
        return (2, low)
    if low == "server.jar":
        return (3, low)
    return (4, low)


def detect_server_jars(server_dir: Path) -> tuple[str, ...]:
    """Safely scan server_dir top-level filenames for regular server JARs (no symlink escapes)."""
    base = Path(server_dir)
    try:
        base_st = os.lstat(base)
    except OSError:
        return ()
    if stat.S_ISLNK(base_st.st_mode) or not stat.S_ISDIR(base_st.st_mode):
        return ()

    base_real = os.path.realpath(base)
    jars: list[str] = []
    try:
        with os.scandir(base) as it:
            for entry in it:
                name = entry.name
                if not name.lower().endswith(".jar"):
                    continue
                try:
                    st = os.lstat(entry.path)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode):
                    continue
                if os.path.commonpath([base_real, os.path.realpath(entry.path)]) != base_real:
                    continue
                jars.append(name)
    except OSError:
        return ()

    non_installers = [j for j in jars if not _INSTALLER_RE.search(j)]
    selected = non_installers if non_installers else jars
    selected.sort(key=_jar_priority)
    return tuple(selected)
