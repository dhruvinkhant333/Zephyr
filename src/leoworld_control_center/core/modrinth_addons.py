"""Curated Modrinth 1-click essentials resolver, installer, and safe remover."""

import json
import os
from pathlib import Path
import stat
import threading
import urllib.parse

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from leoworld_control_center.core.downloads import (
    ArtifactDownloader,
    DownloadCancelledError,
    JsonFetcher,
    download_artifact_verified,
    fetch_json_https,
    validate_https_url,
)
from leoworld_control_center.core.profiles import inspect_server_directory
from leoworld_control_center.models.provisioning import (
    CuratedAddonSpec,
    DownloadArtifact,
    InstalledAddonStatus,
)

MODRINTH_PROJECT_VERSIONS_URL = "https://api.modrinth.com/v2/project/{slug}/version"

CURATED_ADDONS: tuple[CuratedAddonSpec, ...] = (
    CuratedAddonSpec(
        slug="lithium",
        display_name="Lithium",
        category="performance",
        supported_loaders=("fabric",),
        description="Server TPS and chunk-tick optimization with zero gameplay changes.",
        match_prefixes=("lithium",),
    ),
    CuratedAddonSpec(
        slug="ferrite-core",
        display_name="FerriteCore",
        category="performance",
        supported_loaders=("fabric",),
        description="Cuts Minecraft server RAM usage for smoother Host+Play hosting.",
        match_prefixes=("ferritecore", "ferrite-core"),
    ),
    CuratedAddonSpec(
        slug="geyser",
        display_name="GeyserMC",
        category="crossplay",
        supported_loaders=("fabric", "paper"),
        description="Lets Bedrock / mobile friends join your Java server (UDP 19132).",
        match_prefixes=("geyser",),
    ),
    CuratedAddonSpec(
        slug="floodgate",
        display_name="Floodgate",
        category="crossplay",
        supported_loaders=("fabric", "paper"),
        description="Companion add-on for Geyser so Bedrock players join seamlessly.",
        match_prefixes=("floodgate",),
    ),
    CuratedAddonSpec(
        slug="easyauth",
        display_name="EasyAuth",
        category="offline_safety",
        supported_loaders=("fabric",),
        description="Adds login password protection for offline-mode servers.",
        match_prefixes=("easyauth", "easy-auth"),
    ),
    CuratedAddonSpec(
        slug="skinsrestorer",
        display_name="SkinsRestorer",
        category="offline_safety",
        supported_loaders=("fabric", "paper"),
        description="Restores player skins on offline-mode servers.",
        match_prefixes=("skinsrestorer", "skins-restorer"),
    ),
)

CURATED_ADDON_MAP: dict[str, CuratedAddonSpec] = {
    spec.slug: spec for spec in CURATED_ADDONS
}


def target_subdir_for_loader(loader: str) -> str:
    if loader == "fabric":
        return "mods"
    if loader == "paper":
        return "plugins"
    return ""


def _list_jar_filenames_safe(directory: Path) -> list[str]:
    try:
        st = os.lstat(directory)
    except OSError:
        return []
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        return []
    names: list[str] = []
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if entry.name.lower().endswith(".jar"):
                    names.append(entry.name)
    except OSError:
        return []
    return sorted(names)


def detect_installed_filename(
    server_dir: Path,
    spec: CuratedAddonSpec,
    loader: str,
) -> str:
    """Filename-only read-only detection inside mods/ or plugins/ (never reads auth secrets)."""
    sub = target_subdir_for_loader(loader)
    search_dirs = [sub] if sub else ["mods", "plugins"]
    for subdir in search_dirs:
        for fname in _list_jar_filenames_safe(Path(server_dir) / subdir):
            low = fname.lower()
            if any(low.startswith(prefix) for prefix in spec.match_prefixes):
                return fname
    return ""


def build_modrinth_versions_url(
    slug: str,
    loader: str,
    mc_version: str = "",
) -> str:
    if slug not in CURATED_ADDON_MAP:
        raise ValueError(f"Add-on {slug!r} is not in the curated allowlist.")
    params: dict[str, str] = {"loaders": json.dumps([loader])}
    if mc_version.strip():
        params["game_versions"] = json.dumps([mc_version.strip()])
    return f"{MODRINTH_PROJECT_VERSIONS_URL.format(slug=slug)}?{urllib.parse.urlencode(params)}"


def parse_modrinth_latest_artifact(
    spec: CuratedAddonSpec,
    payload: object,
) -> tuple[str, DownloadArtifact | None]:
    """Select the newest matching primary .jar file with SHA-512 hash from Modrinth v2 JSON."""
    if not isinstance(payload, list) or not payload:
        return "", None

    for version in payload:
        if not isinstance(version, dict):
            continue
        files = version.get("files")
        if not isinstance(files, list) or not files:
            continue
        primary_candidates = [
            f for f in files if isinstance(f, dict) and f.get("primary") is True
        ]
        ordered = primary_candidates + [
            f for f in files if isinstance(f, dict) and f.get("primary") is not True
        ]
        for file_entry in ordered:
            fname = str(file_entry.get("filename") or "").strip()
            raw_url = str(file_entry.get("url") or "").strip()
            if not fname.lower().endswith(".jar") or not raw_url:
                continue
            if "/" in fname or "\\" in fname or ".." in fname:
                continue
            hashes = file_entry.get("hashes")
            sha512 = ""
            if isinstance(hashes, dict) and hashes.get("sha512"):
                sha512 = str(hashes["sha512"]).strip()
            size_raw = file_entry.get("size")
            size_bytes = int(size_raw) if isinstance(size_raw, int) and size_raw > 0 else None
            ver_num = str(version.get("version_number") or version.get("name") or "").strip()
            artifact = DownloadArtifact(
                url=validate_https_url(raw_url),
                filename=fname,
                sha512=sha512,
                size_bytes=size_bytes,
                source_label=f"Modrinth ({spec.slug})",
            )
            return ver_num, artifact
    return "", None


def query_curated_addons_sync(
    server_dir: Path,
    *,
    loader_override: str = "",
    mc_version: str = "",
    fetcher: JsonFetcher = fetch_json_https,
) -> tuple[str, tuple[InstalledAddonStatus, ...]]:
    """Inspect server loader & query Modrinth v2 for the 6 curated essentials."""
    base = Path(server_dir)
    if loader_override:
        loader = loader_override
    else:
        inspection = inspect_server_directory(base)
        loader = inspection.loader_hint

    statuses: list[InstalledAddonStatus] = []
    for spec in CURATED_ADDONS:
        installed = detect_installed_filename(base, spec, loader)
        if loader not in spec.supported_loaders:
            if loader == "vanilla":
                note = "Vanilla servers do not support mods or plugins (use Fabric or Paper)."
            elif loader == "unknown":
                note = "Loader unknown — install Fabric or Paper to enable curated add-ons."
            else:
                supported_label = " / ".join(s.title() for s in spec.supported_loaders)
                note = f"Requires {supported_label} (detected: {loader.title()})."
            statuses.append(
                InstalledAddonStatus(
                    spec=spec,
                    installed_filename=installed,
                    compatible=False,
                    note=note,
                )
            )
            continue

        try:
            url = build_modrinth_versions_url(spec.slug, loader, mc_version)
            payload = fetcher(url)
            ver_num, artifact = parse_modrinth_latest_artifact(spec, payload)
        except Exception as exc:
            statuses.append(
                InstalledAddonStatus(
                    spec=spec,
                    installed_filename=installed,
                    compatible=False,
                    note=f"Modrinth lookup unavailable: {exc}",
                )
            )
            continue

        if artifact is None:
            mc_label = f" for MC {mc_version}" if mc_version else ""
            statuses.append(
                InstalledAddonStatus(
                    spec=spec,
                    installed_filename=installed,
                    compatible=False,
                    note=f"No compatible {loader.title()} build found{mc_label}.",
                )
            )
            continue

        statuses.append(
            InstalledAddonStatus(
                spec=spec,
                installed_filename=installed,
                available_version=ver_num,
                compatible=True,
                note=f"Ready for {loader.title()}" + (f" ({ver_num})" if ver_num else ""),
                artifact=artifact,
            )
        )

    return loader, tuple(statuses)


def install_addon_sync(
    server_dir: Path,
    status: InstalledAddonStatus,
    loader: str,
    *,
    downloader: ArtifactDownloader = download_artifact_verified,
    cancel_event: threading.Event | None = None,
    progress_cb=None,
) -> Path:
    """Install a compatible curated add-on JAR with SHA-512 verification into mods/ or plugins/."""
    if status.spec.slug not in CURATED_ADDON_MAP:
        raise ValueError(f"Refusing non-curated add-on: {status.spec.slug!r}")
    if not status.compatible or status.artifact is None:
        raise ValueError(f"{status.spec.display_name} is not compatible with this server.")
    if loader not in status.spec.supported_loaders:
        raise ValueError(f"{status.spec.display_name} does not support loader {loader!r}.")

    subdir = target_subdir_for_loader(loader)
    if not subdir:
        raise ValueError(f"Cannot determine install folder for loader {loader!r}.")

    base = Path(server_dir)
    if base.is_symlink() or not base.is_dir():
        raise ValueError("Server directory is missing or symlinked.")

    target_folder = base / subdir
    if target_folder.is_symlink():
        raise ValueError(f"Refusing to install into symlinked {subdir}/ directory.")
    target_folder.mkdir(parents=True, exist_ok=True)

    fname = status.artifact.filename
    if not fname.lower().endswith(".jar") or "/" in fname or "\\" in fname or ".." in fname:
        raise ValueError(f"Unsafe add-on filename: {fname!r}")

    dest = target_folder / fname
    if not status.artifact.sha512:
        raise ValueError(
            f"Refusing to install {status.spec.display_name} without Modrinth SHA-512 hash."
        )

    def on_progress(done: int, total: int | None) -> None:
        if progress_cb is not None:
            pct = int(100 * done / total) if total else 50
            progress_cb(f"Downloading {status.spec.display_name}...", pct)

    return downloader(status.artifact, dest, cancel_event, on_progress)


def remove_addon_jar_safe(
    server_dir: Path,
    spec: CuratedAddonSpec,
    loader: str,
    filename: str,
) -> Path:
    """Safely remove a single curated add-on JAR strictly confined inside mods/ or plugins/."""
    if spec.slug not in CURATED_ADDON_MAP:
        raise ValueError(f"Refusing non-curated add-on removal: {spec.slug!r}")
    subdir = target_subdir_for_loader(loader)
    if not subdir:
        raise ValueError(f"Unsupported loader for removal: {loader!r}")
    fname = (filename or "").strip()
    if (
        not fname
        or not fname.lower().endswith(".jar")
        or "/" in fname
        or "\\" in fname
        or ".." in fname
    ):
        raise ValueError(f"Unsafe add-on filename: {filename!r}")
    if not any(fname.lower().startswith(p) for p in spec.match_prefixes):
        raise ValueError(
            f"Filename {fname!r} does not match curated add-on {spec.display_name}."
        )

    folder = Path(server_dir) / subdir
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError(f"Folder {subdir}/ is missing or symlinked.")

    target = folder / fname
    folder_real = os.path.realpath(folder)
    target_real = os.path.realpath(target)
    if os.path.commonpath([folder_real, target_real]) != folder_real:
        raise ValueError("Target add-on JAR escapes server folder.")

    st = os.lstat(target)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise ValueError(f"Refusing to remove symlink or non-regular file: {fname!r}")

    target.unlink()
    return target


class _QueryAddonsTask(QRunnable):
    def __init__(self, server_dir: Path, loader: str, mc_version: str, fetcher: JsonFetcher, on_done, on_err):
        super().__init__()
        self._server_dir = server_dir
        self._loader = loader
        self._mc_version = mc_version
        self._fetcher = fetcher
        self._on_done = on_done
        self._on_err = on_err

    def run(self) -> None:
        try:
            detected_loader, items = query_curated_addons_sync(
                self._server_dir,
                loader_override=self._loader,
                mc_version=self._mc_version,
                fetcher=self._fetcher,
            )
        except Exception as exc:
            self._on_err(str(exc))
            return
        self._on_done(detected_loader, list(items))


class _InstallAddonTask(QRunnable):
    def __init__(
        self,
        server_dir: Path,
        status: InstalledAddonStatus,
        loader: str,
        downloader: ArtifactDownloader,
        cancel_event: threading.Event,
        on_progress,
        on_done,
        on_err,
    ):
        super().__init__()
        self._server_dir = server_dir
        self._status = status
        self._loader = loader
        self._downloader = downloader
        self._cancel_event = cancel_event
        self._on_progress = on_progress
        self._on_done = on_done
        self._on_err = on_err

    def run(self) -> None:
        try:
            dest = install_addon_sync(
                self._server_dir,
                self._status,
                self._loader,
                downloader=self._downloader,
                cancel_event=self._cancel_event,
                progress_cb=self._on_progress,
            )
        except DownloadCancelledError:
            self._on_err(self._status.spec.slug, "Add-on installation cancelled.")
            return
        except Exception as exc:
            self._on_err(self._status.spec.slug, str(exc))
            return
        self._on_done(self._status.spec.slug, str(dest))


class ModrinthAddonService(QObject):
    """Single-worker background service for curated Modrinth v2 add-on checks and installs."""

    addons_loaded = Signal(str, list)
    addons_failed = Signal(str)
    install_progress = Signal(str, str, int)
    install_succeeded = Signal(str, str)
    install_failed = Signal(str, str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        fetcher: JsonFetcher | None = None,
        downloader: ArtifactDownloader | None = None,
    ):
        super().__init__(parent)
        self._fetcher: JsonFetcher = fetcher or fetch_json_https
        self._downloader: ArtifactDownloader = downloader or download_artifact_verified
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._cancel_event = threading.Event()
        self._busy = False

    def query_async(
        self,
        server_dir: Path,
        *,
        loader: str = "",
        mc_version: str = "",
    ) -> None:
        task = _QueryAddonsTask(
            Path(server_dir),
            loader,
            mc_version,
            self._fetcher,
            lambda ldr, items: self.addons_loaded.emit(ldr, items),
            lambda err: self.addons_failed.emit(err),
        )
        self._pool.start(task)

    def install_async(
        self,
        server_dir: Path,
        status: InstalledAddonStatus,
        loader: str,
    ) -> bool:
        if self._busy:
            self.install_failed.emit(status.spec.slug, "Another add-on download is in progress.")
            return False
        self._cancel_event = threading.Event()
        self._busy = True

        def done(slug: str, dest: str) -> None:
            self._busy = False
            self.install_succeeded.emit(slug, dest)

        def fail(slug: str, err: str) -> None:
            self._busy = False
            self.install_failed.emit(slug, err)

        task = _InstallAddonTask(
            Path(server_dir),
            status,
            loader,
            self._downloader,
            self._cancel_event,
            lambda msg, pct: self.install_progress.emit(status.spec.slug, msg, pct),
            done,
            fail,
        )
        self._pool.start(task)
        return True

    def cancel(self) -> None:
        self._cancel_event.set()

    def cleanup(self) -> None:
        self._cancel_event.set()
        self._pool.waitForDone(3000)
