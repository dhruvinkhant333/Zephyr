"""Safe HTTPS-only JSON fetching, streaming hash-verified downloads, and safe JRE extraction."""

from collections.abc import Callable
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import tarfile
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request

from leoworld_control_center import __version__
from leoworld_control_center.models.provisioning import DownloadArtifact

USER_AGENT = f"Zephyr/{__version__} (local-first Minecraft Host+Play Hub)"
DEFAULT_TIMEOUT_SEC = 20.0
DEFAULT_MAX_JSON_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
CHUNK_SIZE = 65536

JsonFetcher = Callable[[str], object]
ArtifactDownloader = Callable[
    [DownloadArtifact, Path, threading.Event | None, Callable[[int, int | None], None] | None],
    Path,
]


class DownloadCancelledError(RuntimeError):
    """Raised when an active download or extraction is cancelled by the user."""


def validate_https_url(url: str) -> str:
    """Strictly allow only https:// URLs without control characters or credentials."""
    text = (url or "").strip()
    if not text:
        raise ValueError("Download URL cannot be empty.")
    if any(ch in text for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise ValueError("Download URL contains disallowed whitespace or control characters.")
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        raise ValueError(f"Only HTTPS URLs are permitted: {text!r}")
    return text


def fetch_json_https(
    url: str,
    *,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_bytes: int = DEFAULT_MAX_JSON_BYTES,
) -> object:
    """Fetch and parse a bounded JSON payload strictly over HTTPS."""
    safe_url = validate_https_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        final_url = resp.geturl()
        if final_url:
            validate_https_url(final_url)
        data = resp.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError(f"JSON response exceeded {max_bytes} byte limit.")
    return json.loads(data.decode("utf-8"))


def _safe_target_file(dest_path: Path) -> Path:
    dest = Path(dest_path)
    parent = dest.parent
    if not dest.name or dest.name in (".", "..") or "/" in dest.name or "\\" in dest.name:
        raise ValueError(f"Unsafe destination filename: {dest.name!r}")
    if parent.is_symlink():
        raise ValueError(f"Refusing to write into symlinked directory: {parent}")
    if dest.is_symlink():
        raise ValueError(f"Refusing to overwrite symlinked file: {dest}")
    return dest


def _verify_file_digest(file_path: Path, algorithm: str, expected_hex: str) -> None:
    if not algorithm or not expected_hex:
        return
    hasher = hashlib.new(algorithm)
    with open(file_path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            hasher.update(chunk)
    actual = hasher.hexdigest().lower()
    if actual != expected_hex.lower():
        raise ValueError(
            f"{algorithm.upper()} verification failed for {file_path.name}: "
            f"expected {expected_hex}, got {actual}."
        )


def download_artifact_verified(
    artifact: DownloadArtifact,
    dest_path: Path,
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[int, int | None], None] | None = None,
    *,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_bytes: int = DEFAULT_MAX_DOWNLOAD_BYTES,
) -> Path:
    """Stream an HTTPS artifact to a temp file, verify hash BEFORE os.replace, and return final path."""
    safe_url = validate_https_url(artifact.url)
    dest = _safe_target_file(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    parent_real = os.path.realpath(dest.parent)
    if os.path.commonpath([parent_real, os.path.realpath(dest)]) != parent_real:
        raise ValueError("Destination file resolves outside its parent directory.")

    algo, expected_hex = artifact.expected_digest()
    hasher = hashlib.new(algo) if algo else None

    req = urllib.request.Request(
        safe_url,
        headers={"User-Agent": USER_AGENT},
        method="GET",
    )

    tmp_path: Path | None = None
    downloaded = 0
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dest.parent,
            prefix=f".{dest.name}.",
            suffix=".part",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                final_url = resp.geturl()
                if final_url:
                    validate_https_url(final_url)
                total: int | None = artifact.size_bytes
                cl = resp.headers.get("Content-Length")
                if total is None and cl and cl.isdigit():
                    total = int(cl)
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise DownloadCancelledError("Download cancelled.")
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    downloaded += len(chunk)
                    if downloaded > max_bytes:
                        raise ValueError(
                            f"Download exceeded maximum allowed size ({max_bytes} bytes)."
                        )
                    handle.write(chunk)
                    if hasher is not None:
                        hasher.update(chunk)
                    if progress_cb is not None:
                        progress_cb(downloaded, total)
            handle.flush()
            os.fsync(handle.fileno())

        if hasher is not None and expected_hex:
            actual_hex = hasher.hexdigest().lower()
            if actual_hex != expected_hex:
                raise ValueError(
                    f"{algo.upper()} checksum mismatch for {artifact.filename}: "
                    f"expected {expected_hex}, got {actual_hex}."
                )

        if cancel_event is not None and cancel_event.is_set():
            raise DownloadCancelledError("Download cancelled.")

        os.replace(tmp_path, dest)
        tmp_path = None
        return dest
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def write_bytes_verified_atomic(
    data: bytes,
    dest_path: Path,
    artifact: DownloadArtifact,
) -> Path:
    """Test-friendly atomic helper that verifies digest before writing final destination."""
    dest = _safe_target_file(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    algo, expected_hex = artifact.expected_digest()
    if algo and expected_hex:
        actual = hashlib.new(algo, data).hexdigest().lower()
        if actual != expected_hex:
            raise ValueError(
                f"{algo.upper()} checksum mismatch for {artifact.filename}: "
                f"expected {expected_hex}, got {actual}."
            )
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=dest.parent,
            prefix=f".{dest.name}.",
            suffix=".part",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest)
        tmp_path = None
        return dest
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _validate_tar_member(member: tarfile.TarInfo, dest_real: str) -> None:
    name = member.name
    if not name or "\x00" in name:
        raise ValueError("Archive contains empty or invalid member name.")
    if name.startswith("/") or name.startswith("\\"):
        raise ValueError(f"Archive contains unsafe absolute path: {name!r}")
    parts = Path(name).parts
    if ".." in parts:
        raise ValueError(f"Archive contains path traversal entry: {name!r}")

    target_real = os.path.realpath(os.path.join(dest_real, name))
    if os.path.commonpath([dest_real, target_real]) != dest_real:
        raise ValueError(f"Archive member escapes destination directory: {name!r}")

    if member.issym() or member.islnk():
        link_target = member.linkname
        if not link_target or link_target.startswith("/"):
            raise ValueError(f"Archive contains unsafe absolute link: {name!r} -> {link_target!r}")
        if member.issym():
            resolved = os.path.realpath(
                os.path.join(os.path.dirname(target_real), link_target)
            )
        else:
            resolved = os.path.realpath(os.path.join(dest_real, link_target))
        if os.path.commonpath([dest_real, resolved]) != dest_real:
            raise ValueError(
                f"Archive link escapes destination directory: {name!r} -> {link_target!r}"
            )


def extract_jre_tarball_safely(
    tar_path: Path,
    dest_dir: Path,
    *,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Safely extract an Adoptium JRE .tar.gz and return the verified bin/java path."""
    dest = Path(dest_dir)
    if dest.is_symlink():
        raise ValueError(f"Refusing to extract JRE into symlinked path: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    staging = Path(
        tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}-extract-")
    )
    try:
        staging_real = os.path.realpath(staging)
        with tarfile.open(tar_path, mode="r:gz") as tf:
            members = tf.getmembers()
            for member in members:
                if cancel_event is not None and cancel_event.is_set():
                    raise DownloadCancelledError("JRE extraction cancelled.")
                _validate_tar_member(member, staging_real)
            tf.extractall(path=staging, members=members, filter="data")

        java_candidates = sorted(staging.glob("*/bin/java"))
        if not java_candidates:
            direct = staging / "bin" / "java"
            if direct.is_file():
                java_candidates = [direct]
        if not java_candidates:
            raise ValueError("Extracted JRE archive does not contain bin/java.")

        extracted_java = java_candidates[0]
        extracted_root = extracted_java.parent.parent
        st = os.lstat(extracted_java)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Extracted bin/java is not a regular executable file.")
        os.chmod(extracted_java, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

        if dest.exists():
            backup = Path(
                tempfile.mkdtemp(dir=dest.parent, prefix=f".{dest.name}-old-")
            )
            shutil.rmtree(backup, ignore_errors=True)
            os.replace(dest, backup)
            try:
                os.replace(extracted_root, dest)
            finally:
                shutil.rmtree(backup, ignore_errors=True)
        else:
            os.replace(extracted_root, dest)

        final_java = dest / "bin" / "java"
        if not final_java.is_file():
            raise ValueError("Verified bin/java missing after extraction move.")
        return final_java
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
