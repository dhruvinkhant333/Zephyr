"""Server provisioning resolvers (Paper Fill v3, Fabric Meta v2, Vanilla Piston Meta v2, Adoptium v3) and background worker."""

import os
from pathlib import Path
import platform
import tempfile
import threading

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from leoworld_control_center.core.downloads import (
    ArtifactDownloader,
    DownloadCancelledError,
    JsonFetcher,
    download_artifact_verified,
    extract_jre_tarball_safely,
    fetch_json_https,
    validate_https_url,
)
from leoworld_control_center.core.java_runtime import (
    discover_java_runtimes,
    required_java_major,
    select_java_runtime,
)
from leoworld_control_center.models.profile import ServerProfile, slugify_profile_id
from leoworld_control_center.models.provisioning import (
    CreateServerRequest,
    DownloadArtifact,
    ServerEngine,
)

PAPER_PROJECT_URL = "https://fill.papermc.io/v3/projects/paper"
PAPER_BUILDS_URL_TMPL = "https://fill.papermc.io/v3/projects/paper/versions/{mc_version}/builds"

FABRIC_GAME_URL = "https://meta.fabricmc.net/v2/versions/game"
FABRIC_LOADER_URL = "https://meta.fabricmc.net/v2/versions/loader"
FABRIC_INSTALLER_URL = "https://meta.fabricmc.net/v2/versions/installer"
FABRIC_SERVER_JAR_TMPL = (
    "https://meta.fabricmc.net/v2/versions/loader/{mc}/{loader}/{installer}/server/jar"
)

VANILLA_MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
ADOPTIUM_LATEST_URL_TMPL = (
    "https://api.adoptium.net/v3/assets/latest/{major}/hotspot"
    "?os=linux&architecture={arch}&image_type=jre"
)

FALLBACK_MC_VERSIONS: tuple[str, ...] = ("1.21.4", "1.21.1", "1.20.6", "1.20.4", "1.19.4")


def default_runtimes_root() -> Path:
    return Path.home() / ".local" / "share" / "zephyr" / "runtimes"


def _adoptium_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "x64"
    if machine in ("aarch64", "arm64"):
        return "aarch64"
    return "x64"


# ---------------------------------------------------------------------------
# Pure API Parsers & Resolvers (100% testable with mock JSON payloads)
# ---------------------------------------------------------------------------


def parse_paper_versions(payload: object) -> list[str]:
    """Parse Paper Fill v3 project payload into version list (newest first)."""
    if not isinstance(payload, dict):
        return []
    versions = payload.get("versions")
    if isinstance(versions, dict):
        # Fill v3 groups versions by major line: {"1.21": ["1.21.4", "1.21.1"], ...}
        flat: list[str] = []
        for group_items in versions.values():
            if isinstance(group_items, list):
                flat.extend(str(v) for v in group_items if isinstance(v, str))
        return flat
    if isinstance(versions, list):
        return [str(v) for v in versions if isinstance(v, str)]
    return []


def resolve_paper_artifact(
    mc_version: str,
    fetcher: JsonFetcher = fetch_json_https,
) -> DownloadArtifact:
    """Resolve latest stable Paper Fill v3 server JAR URL + SHA-256."""
    builds_payload = fetcher(PAPER_BUILDS_URL_TMPL.format(mc_version=mc_version))
    builds: list[dict[str, object]] = []
    if isinstance(builds_payload, list):
        builds = [b for b in builds_payload if isinstance(b, dict)]
    elif isinstance(builds_payload, dict) and isinstance(builds_payload.get("builds"), list):
        builds = [b for b in builds_payload["builds"] if isinstance(b, dict)]

    if not builds:
        raise ValueError(f"No Paper builds found for Minecraft {mc_version}.")

    stable = [
        b
        for b in builds
        if str(b.get("channel", "")).upper() in ("STABLE", "DEFAULT", "")
    ]
    candidates = stable if stable else builds
    chosen = max(candidates, key=lambda b: int(b.get("id") or b.get("build") or 0))
    downloads = chosen.get("downloads")
    if not isinstance(downloads, dict):
        raise ValueError(f"Paper build payload for {mc_version} is missing downloads.")

    entry = downloads.get("server:default") or downloads.get("application")
    if not isinstance(entry, dict):
        raise ValueError(f"Paper build payload for {mc_version} lacks server JAR entry.")

    raw_url = str(entry.get("url") or "").strip()
    if not raw_url:
        raise ValueError(f"Paper build payload for {mc_version} is missing download URL.")
    safe_url = validate_https_url(raw_url)
    filename = str(entry.get("name") or f"paper-{mc_version}.jar").strip()
    checksums = entry.get("checksums")
    sha256 = ""
    if isinstance(checksums, dict) and checksums.get("sha256"):
        sha256 = str(checksums["sha256"]).strip()
    elif entry.get("sha256"):
        sha256 = str(entry["sha256"]).strip()
    size_raw = entry.get("size")
    size_bytes = int(size_raw) if isinstance(size_raw, int) and size_raw > 0 else None

    return DownloadArtifact(
        url=safe_url,
        filename=filename,
        sha256=sha256,
        size_bytes=size_bytes,
        source_label="PaperMC Fill v3",
        required_java_major=required_java_major(mc_version),
    )


def parse_fabric_game_versions(payload: object) -> list[str]:
    if not isinstance(payload, list):
        return []
    return [
        str(item["version"])
        for item in payload
        if isinstance(item, dict) and item.get("stable") is True and isinstance(item.get("version"), str)
    ]


def resolve_fabric_artifact(
    mc_version: str,
    fetcher: JsonFetcher = fetch_json_https,
) -> DownloadArtifact:
    """Resolve direct executable Fabric server JAR URL via Fabric Meta v2."""
    loaders = fetcher(FABRIC_LOADER_URL)
    installers = fetcher(FABRIC_INSTALLER_URL)
    if not isinstance(loaders, list) or not loaders:
        raise ValueError("Unable to retrieve Fabric loader versions.")
    if not isinstance(installers, list) or not installers:
        raise ValueError("Unable to retrieve Fabric installer versions.")

    stable_loaders = [l for l in loaders if isinstance(l, dict) and l.get("stable") is True]
    loader_ver = str((stable_loaders[0] if stable_loaders else loaders[0]).get("version") or "").strip()

    stable_inst = [i for i in installers if isinstance(i, dict) and i.get("stable") is True]
    installer_ver = str((stable_inst[0] if stable_inst else installers[0]).get("version") or "").strip()

    if not loader_ver or not installer_ver:
        raise ValueError("Fabric Meta v2 returned incomplete loader/installer metadata.")

    url = validate_https_url(
        FABRIC_SERVER_JAR_TMPL.format(
            mc=mc_version, loader=loader_ver, installer=installer_ver
        )
    )
    return DownloadArtifact(
        url=url,
        filename=f"fabric-server-mc.{mc_version}-loader.{loader_ver}-launcher.{installer_ver}.jar",
        source_label="Fabric Meta v2",
        required_java_major=required_java_major(mc_version),
    )


def parse_vanilla_versions(payload: object) -> list[str]:
    if not isinstance(payload, dict):
        return []
    versions = payload.get("versions")
    if not isinstance(versions, list):
        return []
    return [
        str(item["id"])
        for item in versions
        if isinstance(item, dict) and item.get("type") == "release" and isinstance(item.get("id"), str)
    ]


def resolve_vanilla_artifact(
    mc_version: str,
    fetcher: JsonFetcher = fetch_json_https,
) -> DownloadArtifact:
    """Resolve Vanilla server JAR URL + SHA-1 via Mojang Piston Meta v2."""
    manifest = fetcher(VANILLA_MANIFEST_URL)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("versions"), list):
        raise ValueError("Invalid Mojang version manifest payload.")

    meta_url = ""
    for entry in manifest["versions"]:
        if isinstance(entry, dict) and entry.get("id") == mc_version:
            meta_url = str(entry.get("url") or "").strip()
            break
    if not meta_url:
        raise ValueError(f"Minecraft version {mc_version!r} not found in Mojang manifest.")

    version_json = fetcher(validate_https_url(meta_url))
    if not isinstance(version_json, dict):
        raise ValueError(f"Invalid Mojang version metadata for {mc_version}.")
    downloads = version_json.get("downloads")
    server = downloads.get("server") if isinstance(downloads, dict) else None
    if not isinstance(server, dict) or not server.get("url"):
        raise ValueError(f"Minecraft {mc_version} does not provide a server JAR download.")

    req_java: int | None = required_java_major(mc_version)
    jv = version_json.get("javaVersion")
    if isinstance(jv, dict) and isinstance(jv.get("majorVersion"), int):
        req_java = int(jv["majorVersion"])

    return DownloadArtifact(
        url=validate_https_url(str(server["url"])),
        filename="server.jar",
        sha1=str(server.get("sha1") or "").strip(),
        size_bytes=int(server["size"]) if isinstance(server.get("size"), int) else None,
        source_label="Mojang Piston Meta v2 (SHA-1 verified)",
        required_java_major=req_java,
    )


def resolve_adoptium_jre_artifact(
    major_version: int,
    fetcher: JsonFetcher = fetch_json_https,
    *,
    arch: str | None = None,
) -> DownloadArtifact:
    """Resolve Linux Adoptium Temurin JRE .tar.gz URL + SHA-256 checksum."""
    target_arch = arch or _adoptium_arch()
    url = ADOPTIUM_LATEST_URL_TMPL.format(major=int(major_version), arch=target_arch)
    payload = fetcher(url)
    if not isinstance(payload, list) or not payload:
        raise ValueError(f"No Adoptium Temurin JRE {major_version} asset found for Linux/{target_arch}.")

    binary = payload[0].get("binary") if isinstance(payload[0], dict) else None
    pkg = binary.get("package") if isinstance(binary, dict) else None
    if not isinstance(pkg, dict) or not pkg.get("link"):
        raise ValueError(f"Adoptium API payload missing JRE package link for Java {major_version}.")

    return DownloadArtifact(
        url=validate_https_url(str(pkg["link"])),
        filename=str(pkg.get("name") or f"temurin-{major_version}-jre.tar.gz"),
        sha256=str(pkg.get("checksum") or "").strip(),
        size_bytes=int(pkg["size"]) if isinstance(pkg.get("size"), int) else None,
        source_label=f"Adoptium Temurin JRE {major_version}",
        required_java_major=major_version,
    )


def fetch_engine_versions(
    engine: ServerEngine,
    fetcher: JsonFetcher = fetch_json_https,
) -> list[str]:
    if engine == "paper":
        return parse_paper_versions(fetcher(PAPER_PROJECT_URL))
    if engine == "fabric":
        return parse_fabric_game_versions(fetcher(FABRIC_GAME_URL))
    return parse_vanilla_versions(fetcher(VANILLA_MANIFEST_URL))


def resolve_server_artifact(
    engine: ServerEngine,
    mc_version: str,
    fetcher: JsonFetcher = fetch_json_https,
) -> DownloadArtifact:
    if engine == "paper":
        return resolve_paper_artifact(mc_version, fetcher=fetcher)
    if engine == "fabric":
        return resolve_fabric_artifact(mc_version, fetcher=fetcher)
    return resolve_vanilla_artifact(mc_version, fetcher=fetcher)


def build_initial_server_properties(request: CreateServerRequest) -> str:
    """Build safe local-first initial server.properties text."""
    if request.hardware_profile == "dedicated_high_spec":
        max_players, view_dist, sim_dist = 20, 10, 8
    else:
        max_players, view_dist, sim_dist = 8, 8, 6

    online_mode = "false" if request.offline_mode else "true"
    enforce_secure = "false" if request.offline_mode else "true"
    whitelist = "true" if request.offline_mode else "false"
    enforce_wl = "true" if request.offline_mode else "false"

    lines = [
        "# Generated by Zephyr Host+Play Hub",
        "server-ip=127.0.0.1",
        f"server-port={request.port}",
        f"max-players={max_players}",
        f"view-distance={view_dist}",
        f"simulation-distance={sim_dist}",
        "difficulty=normal",
        f"online-mode={online_mode}",
        f"enforce-secure-profile={enforce_secure}",
        f"white-list={whitelist}",
        f"enforce-whitelist={enforce_wl}",
        "enable-status=true",
    ]
    return "\n".join(lines) + "\n"


def _write_text_atomic(path: Path, text: str) -> None:
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def create_server_sync(
    request: CreateServerRequest,
    *,
    existing_ids: frozenset[str] = frozenset(),
    fetcher: JsonFetcher = fetch_json_https,
    downloader: ArtifactDownloader = download_artifact_verified,
    runtimes_root: Path | None = None,
    discover_runtimes_fn=None,
    cancel_event: threading.Event | None = None,
    progress_cb=None,
) -> ServerProfile:
    """Execute validated server provisioning synchronously (called from worker thread)."""
    def report(msg: str, pct: int) -> None:
        if progress_cb is not None:
            progress_cb(msg, max(0, min(100, int(pct))))

    def check_cancelled() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelledError("Server creation cancelled.")

    target_dir = Path(request.target_dir)
    report(f"Resolving {request.engine.title()} {request.minecraft_version}...", 10)
    artifact = resolve_server_artifact(
        request.engine, request.minecraft_version, fetcher=fetcher
    )
    check_cancelled()

    req_java = artifact.required_java_major or required_java_major(request.minecraft_version)
    selected_java_path = ""
    if req_java is not None:
        report(f"Checking Java {req_java}+ runtime...", 25)
        rt_discover = discover_runtimes_fn or discover_java_runtimes
        runtimes = rt_discover()
        chosen_rt = select_java_runtime(runtimes, mc_version=request.minecraft_version)
        if chosen_rt is not None and (chosen_rt.major_version or 0) >= req_java:
            selected_java_path = chosen_rt.path
        elif request.auto_download_java:
            report(f"Downloading Adoptium Temurin JRE {req_java}...", 35)
            jre_root = Path(runtimes_root) if runtimes_root is not None else default_runtimes_root()
            jre_root.mkdir(parents=True, exist_ok=True)
            jre_artifact = resolve_adoptium_jre_artifact(req_java, fetcher=fetcher)
            tar_dest = jre_root / jre_artifact.filename
            try:
                downloader(
                    jre_artifact,
                    tar_dest,
                    cancel_event,
                    lambda done, total: report(
                        f"Downloading Java {req_java}...",
                        35 + (int(25 * done / total) if total else 10),
                    ),
                )
                report(f"Extracting Java {req_java} runtime...", 62)
                java_bin = extract_jre_tarball_safely(
                    tar_dest, jre_root / f"temurin-{req_java}", cancel_event=cancel_event
                )
                selected_java_path = str(java_bin)
            finally:
                try:
                    tar_dest.unlink(missing_ok=True)
                except OSError:
                    pass

    check_cancelled()
    target_dir.mkdir(parents=True, exist_ok=True)

    jar_dest = target_dir / artifact.filename
    report(f"Downloading {artifact.filename}...", 70)
    downloader(
        artifact,
        jar_dest,
        cancel_event,
        lambda done, total: report(
            f"Downloading {artifact.filename}...",
            70 + (int(20 * done / total) if total else 10),
        ),
    )
    check_cancelled()

    report("Writing safe server configuration...", 92)
    _write_text_atomic(
        target_dir / "eula.txt",
        "# Accepted explicitly via Zephyr Create Server wizard\neula=true\n",
    )
    _write_text_atomic(
        target_dir / "server.properties",
        build_initial_server_properties(request),
    )

    base_id = slugify_profile_id(request.name)
    profile_id = base_id
    if profile_id in existing_ids:
        for idx in range(2, 1000):
            cand = f"{base_id[:58]}-{idx}"
            if cand not in existing_ids:
                profile_id = cand
                break

    report("Server ready!", 100)
    return ServerProfile(
        profile_id=profile_id,
        name=request.name.strip(),
        server_dir=str(target_dir),
        backup_dir=request.backup_dir.strip(),
        runner_mode="managed_process",
        port=request.port,
        server_jar=artifact.filename,
        java_path=selected_java_path,
        min_ram_mib=request.min_ram_mib,
        max_ram_mib=request.max_ram_mib,
        jvm_preset=request.jvm_preset,
        cpu_nice=request.cpu_nice,
        minecraft_version=request.minecraft_version,
    )


class _VersionsTask(QRunnable):
    def __init__(self, engine: ServerEngine, fetcher: JsonFetcher, on_done, on_err):
        super().__init__()
        self._engine = engine
        self._fetcher = fetcher
        self._on_done = on_done
        self._on_err = on_err

    def run(self) -> None:
        try:
            versions = fetch_engine_versions(self._engine, fetcher=self._fetcher)
        except Exception as exc:
            self._on_err(self._engine, str(exc))
            return
        self._on_done(self._engine, versions)


class _CreateServerTask(QRunnable):
    def __init__(
        self,
        request: CreateServerRequest,
        existing_ids: frozenset[str],
        fetcher: JsonFetcher,
        downloader: ArtifactDownloader,
        runtimes_root: Path | None,
        cancel_event: threading.Event,
        on_progress,
        on_success,
        on_error,
    ):
        super().__init__()
        self._request = request
        self._existing_ids = existing_ids
        self._fetcher = fetcher
        self._downloader = downloader
        self._runtimes_root = runtimes_root
        self._cancel_event = cancel_event
        self._on_progress = on_progress
        self._on_success = on_success
        self._on_error = on_error

    def run(self) -> None:
        try:
            profile = create_server_sync(
                self._request,
                existing_ids=self._existing_ids,
                fetcher=self._fetcher,
                downloader=self._downloader,
                runtimes_root=self._runtimes_root,
                cancel_event=self._cancel_event,
                progress_cb=self._on_progress,
            )
        except DownloadCancelledError:
            self._on_error("Server creation cancelled.")
            return
        except Exception as exc:
            self._on_error(str(exc))
            return
        self._on_success(profile)


class ServerCreationService(QObject):
    """Single-worker background service for version lookups and new server creation."""

    versions_loaded = Signal(str, list)
    versions_failed = Signal(str, str)
    progress_changed = Signal(str, int)
    creation_succeeded = Signal(object)
    creation_failed = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        fetcher: JsonFetcher | None = None,
        downloader: ArtifactDownloader | None = None,
        runtimes_root: Path | None = None,
    ):
        super().__init__(parent)
        self._fetcher: JsonFetcher = fetcher or fetch_json_https
        self._downloader: ArtifactDownloader = downloader or download_artifact_verified
        self._runtimes_root = runtimes_root
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._cancel_event = threading.Event()
        self._busy = False

    @property
    def is_busy(self) -> bool:
        return self._busy

    def fetch_versions_async(self, engine: ServerEngine) -> None:
        task = _VersionsTask(
            engine,
            self._fetcher,
            lambda eng, vers: self.versions_loaded.emit(eng, vers),
            lambda eng, err: self.versions_failed.emit(eng, err),
        )
        self._pool.start(task)

    def create_server_async(
        self,
        request: CreateServerRequest,
        existing_ids: frozenset[str] = frozenset(),
    ) -> bool:
        if self._busy:
            self.creation_failed.emit("Another server creation is already running.")
            return False
        self._cancel_event = threading.Event()
        self._busy = True

        def handle_success(profile: ServerProfile) -> None:
            self._busy = False
            self.creation_succeeded.emit(profile)

        def handle_error(message: str) -> None:
            self._busy = False
            self.creation_failed.emit(message)

        task = _CreateServerTask(
            request,
            existing_ids,
            self._fetcher,
            self._downloader,
            self._runtimes_root,
            self._cancel_event,
            lambda msg, pct: self.progress_changed.emit(msg, pct),
            handle_success,
            handle_error,
        )
        self._pool.start(task)
        return True

    def cancel(self) -> None:
        self._cancel_event.set()

    def cleanup(self) -> None:
        self._cancel_event.set()
        self._pool.waitForDone(3000)
