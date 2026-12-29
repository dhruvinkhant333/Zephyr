"""Offline unit & UI tests for safe downloads, JRE extraction, server creation APIs, and CreateServerDialog."""

import hashlib
import io
from pathlib import Path
import tarfile

import pytest
from PySide6.QtWidgets import QApplication

from leoworld_control_center.core.downloads import (
    extract_jre_tarball_safely,
    validate_https_url,
    write_bytes_verified_atomic,
)
from leoworld_control_center.core.server_creator import (
    ADOPTIUM_LATEST_URL_TMPL,
    FABRIC_INSTALLER_URL,
    FABRIC_LOADER_URL,
    PAPER_BUILDS_URL_TMPL,
    PAPER_PROJECT_URL,
    ServerCreationService,
    VANILLA_MANIFEST_URL,
    build_initial_server_properties,
    create_server_sync,
    parse_paper_versions,
    resolve_adoptium_jre_artifact,
    resolve_fabric_artifact,
    resolve_paper_artifact,
    resolve_vanilla_artifact,
)
from leoworld_control_center.models.provisioning import (
    CreateServerRequest,
    DownloadArtifact,
)
from leoworld_control_center.ui.components.create_server_dialog import (
    CreateServerDialog,
)


def _make_tar_gz(path: Path, entries: list[tuple[str, bytes, str | None]]) -> Path:
    """Create a synthetic tar.gz archive. entries: (name, data, symlink_target)."""
    with tarfile.open(path, "w:gz") as tf:
        for name, data, sym_target in entries:
            info = tarfile.TarInfo(name=name)
            if sym_target is not None:
                info.type = tarfile.SYMTYPE
                info.linkname = sym_target
                tf.addfile(info)
            else:
                info.size = len(data)
                info.mode = 0o755
                tf.addfile(info, io.BytesIO(data))
    return path


# ---------------------------------------------------------------------------
# 1. HTTPS Guard, Hash Verification & Tar-Slip Protection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "http://example.com/file.jar",
        "file:///etc/passwd",
        "ftp://example.com/file.jar",
        "https://example.com/bad url.jar",
        "https://example.com/a\nb",
    ],
)
def test_validate_https_url_rejects_unsafe_urls(bad_url):
    with pytest.raises(ValueError):
        validate_https_url(bad_url)


def test_validate_https_url_accepts_clean_https():
    assert validate_https_url("https://fill.papermc.io/v3/projects/paper") == (
        "https://fill.papermc.io/v3/projects/paper"
    )


def test_hash_verification_rejects_mismatch_and_leaves_target_untouched(tmp_path):
    dest = tmp_path / "server.jar"
    dest.write_bytes(b"existing-good")
    payload = b"corrupted-bytes"
    expected_sha256 = hashlib.sha256(b"different-bytes").hexdigest()
    art = DownloadArtifact(
        url="https://example.com/server.jar",
        filename="server.jar",
        sha256=expected_sha256,
    )
    with pytest.raises(ValueError, match="SHA256 checksum mismatch"):
        write_bytes_verified_atomic(payload, dest, art)
    assert dest.read_bytes() == b"existing-good"
    assert list(tmp_path.glob("*.part")) == []

    # SHA-512 mismatch also rejected
    art512 = DownloadArtifact(
        url="https://example.com/mod.jar",
        filename="mod.jar",
        sha512=hashlib.sha512(b"good").hexdigest(),
    )
    new_dest = tmp_path / "mod.jar"
    with pytest.raises(ValueError, match="SHA512 checksum mismatch"):
        write_bytes_verified_atomic(b"bad", new_dest, art512)
    assert not new_dest.exists()


def test_extract_jre_tarball_safely_valid_and_rejects_tar_slip(tmp_path):
    good_tar = _make_tar_gz(
        tmp_path / "good.tar.gz",
        [("jdk-21/bin/java", b"#!/bin/sh\necho java\n", None)],
    )
    java_bin = extract_jre_tarball_safely(good_tar, tmp_path / "temurin-21")
    assert java_bin.is_file()
    assert java_bin == tmp_path / "temurin-21" / "bin" / "java"

    # Traversal entry ../evil rejected
    evil_traversal = _make_tar_gz(
        tmp_path / "evil-traversal.tar.gz",
        [("../evil.txt", b"pwn", None)],
    )
    with pytest.raises(ValueError, match="traversal|escapes|absolute"):
        extract_jre_tarball_safely(evil_traversal, tmp_path / "out-1")

    # Escaping symlink rejected
    evil_symlink = _make_tar_gz(
        tmp_path / "evil-sym.tar.gz",
        [("jdk-21/bin/escape", b"", "../../../../etc/passwd")],
    )
    with pytest.raises(ValueError, match="escapes|unsafe"):
        extract_jre_tarball_safely(evil_symlink, tmp_path / "out-2")


# ---------------------------------------------------------------------------
# 2. API Parsers & Resolvers (Mock JSON Payloads)
# ---------------------------------------------------------------------------


def test_paper_fill_v3_parser_and_resolver():
    proj_payload = {"versions": {"1.21": ["1.21.4", "1.21.1"]}}
    assert parse_paper_versions(proj_payload) == ["1.21.4", "1.21.1"]

    sha = hashlib.sha256(b"paper-jar").hexdigest()
    builds_payload = [
        {
            "id": 150,
            "channel": "EXPERIMENTAL",
            "downloads": {
                "server:default": {
                    "name": "paper-1.21.4-150.jar",
                    "url": "https://fill-data.papermc.io/paper-1.21.4-150.jar",
                    "checksums": {"sha256": sha},
                    "size": 1000,
                }
            },
        },
        {
            "id": 142,
            "channel": "STABLE",
            "downloads": {
                "server:default": {
                    "name": "paper-1.21.4-142.jar",
                    "url": "https://fill-data.papermc.io/paper-1.21.4-142.jar",
                    "checksums": {"sha256": sha},
                    "size": 999,
                }
            },
        },
    ]

    def fake_fetch(url):
        assert url == PAPER_BUILDS_URL_TMPL.format(mc_version="1.21.4")
        return builds_payload

    art = resolve_paper_artifact("1.21.4", fetcher=fake_fetch)
    assert art.filename == "paper-1.21.4-142.jar"
    assert art.sha256 == sha
    assert art.required_java_major == 21


def test_fabric_meta_v2_and_vanilla_piston_and_adoptium_resolvers():
    def fake_fabric(url):
        if url == FABRIC_LOADER_URL:
            return [{"version": "0.16.10", "stable": True}]
        if url == FABRIC_INSTALLER_URL:
            return [{"version": "1.0.1", "stable": True}]
        raise AssertionError(url)

    f_art = resolve_fabric_artifact("1.21.4", fetcher=fake_fabric)
    assert f_art.url == (
        "https://meta.fabricmc.net/v2/versions/loader/1.21.4/0.16.10/1.0.1/server/jar"
    )
    assert f_art.required_java_major == 21

    sha1 = hashlib.sha1(b"vanilla-jar").hexdigest()

    def fake_vanilla(url):
        if url == VANILLA_MANIFEST_URL:
            return {
                "versions": [
                    {
                        "id": "1.21.4",
                        "type": "release",
                        "url": "https://piston-meta.mojang.com/v1/packages/abc/1.21.4.json",
                    }
                ]
            }
        return {
            "javaVersion": {"majorVersion": 21},
            "downloads": {
                "server": {
                    "url": "https://piston-data.mojang.com/v1/objects/xyz/server.jar",
                    "sha1": sha1,
                    "size": 50000,
                }
            },
        }

    v_art = resolve_vanilla_artifact("1.21.4", fetcher=fake_vanilla)
    assert v_art.filename == "server.jar"
    assert v_art.sha1 == sha1
    assert "SHA-1" in v_art.source_label
    assert v_art.required_java_major == 21

    jre_sha = hashlib.sha256(b"jre-tar").hexdigest()

    def fake_adoptium(url):
        assert url == ADOPTIUM_LATEST_URL_TMPL.format(major=21, arch="x64")
        return [
            {
                "binary": {
                    "package": {
                        "name": "OpenJDK21U-jre_x64_linux.tar.gz",
                        "link": "https://github.com/adoptium/jre21.tar.gz",
                        "checksum": jre_sha,
                        "size": 45000000,
                    }
                }
            }
        ]

    j_art = resolve_adoptium_jre_artifact(21, fetcher=fake_adoptium, arch="x64")
    assert j_art.sha256 == jre_sha
    assert j_art.filename == "OpenJDK21U-jre_x64_linux.tar.gz"


# ---------------------------------------------------------------------------
# 3. End-to-End Provisioning & Request Validation
# ---------------------------------------------------------------------------


def test_create_server_request_rejects_unaccepted_eula_and_nonempty_dir(tmp_path):
    with pytest.raises(ValueError, match="EULA"):
        CreateServerRequest(
            name="Bad",
            target_dir=str(tmp_path / "new-dir"),
            engine="paper",
            minecraft_version="1.21.4",
            eula_accepted=False,
        )

    nonempty = tmp_path / "nonempty"
    nonempty.mkdir()
    (nonempty / "keep.txt").write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError, match="not empty"):
        CreateServerRequest(
            name="Bad",
            target_dir=str(nonempty),
            engine="paper",
            minecraft_version="1.21.4",
            eula_accepted=True,
        )


def test_create_server_sync_offline_safe_defaults_and_jre_download(tmp_path):
    srv_dir = tmp_path / "friends-smp"
    rt_root = tmp_path / "runtimes"
    jar_bytes = b"synthetic-paper-server-jar"
    jar_sha = hashlib.sha256(jar_bytes).hexdigest()

    jre_tar_src = _make_tar_gz(
        tmp_path / "src-jre.tar.gz",
        [("jdk-21.0.5+11-jre/bin/java", b"#!/bin/sh\n", None)],
    )
    jre_bytes = jre_tar_src.read_bytes()
    jre_sha = hashlib.sha256(jre_bytes).hexdigest()

    def fake_fetch(url):
        if "papermc.io" in url and url.endswith("/builds"):
            return [
                {
                    "id": 100,
                    "channel": "STABLE",
                    "downloads": {
                        "server:default": {
                            "name": "paper-1.21.4-100.jar",
                            "url": "https://fill-data.papermc.io/paper-1.21.4-100.jar",
                            "checksums": {"sha256": jar_sha},
                            "size": len(jar_bytes),
                        }
                    },
                }
            ]
        if "adoptium.net" in url:
            return [
                {
                    "binary": {
                        "package": {
                            "name": "temurin-21-jre.tar.gz",
                            "link": "https://github.com/adoptium/temurin-21-jre.tar.gz",
                            "checksum": jre_sha,
                            "size": len(jre_bytes),
                        }
                    }
                }
            ]
        raise AssertionError(url)

    def fake_download(art, dest, cancel_event, progress_cb):
        data = jre_bytes if art.filename.endswith(".tar.gz") else jar_bytes
        if progress_cb:
            progress_cb(len(data), len(data))
        return write_bytes_verified_atomic(data, dest, art)

    req = CreateServerRequest(
        name="Friends SMP",
        target_dir=str(srv_dir),
        engine="paper",
        minecraft_version="1.21.4",
        port=25571,
        hardware_profile="laptop_host_play",
        min_ram_mib=1024,
        max_ram_mib=4096,
        offline_mode=True,
        eula_accepted=True,
        auto_download_java=True,
    )

    profile = create_server_sync(
        req,
        fetcher=fake_fetch,
        downloader=fake_download,
        runtimes_root=rt_root,
        discover_runtimes_fn=lambda: (),
    )

    assert profile.runner_mode == "managed_process"
    assert profile.server_jar == "paper-1.21.4-100.jar"
    assert profile.port == 25571
    assert profile.java_path == str(rt_root / "temurin-21" / "bin" / "java")
    assert Path(profile.java_path).is_file()
    assert (srv_dir / "paper-1.21.4-100.jar").read_bytes() == jar_bytes
    assert "eula=true" in (srv_dir / "eula.txt").read_text(encoding="utf-8")

    props_text = (srv_dir / "server.properties").read_text(encoding="utf-8")
    assert "server-ip=127.0.0.1" in props_text
    assert "server-port=25571" in props_text
    assert "max-players=8" in props_text
    assert "view-distance=8" in props_text
    assert "simulation-distance=6" in props_text
    assert "online-mode=false" in props_text
    assert "enforce-secure-profile=false" in props_text
    assert "white-list=true" in props_text
    assert "enforce-whitelist=true" in props_text


def test_create_server_dialog_eula_gates_create_button(tmp_path):
    _app = QApplication.instance() or QApplication([])
    svc = ServerCreationService(fetcher=lambda _u: {})
    dlg = CreateServerDialog(svc, auto_fetch_versions=False)

    assert dlg.eula_check.isChecked() is False
    assert dlg.create_button.isEnabled() is False

    dlg.name_edit.setText("My New SMP")
    dlg.dir_edit.setText(str(tmp_path / "my-new-smp"))
    dlg.offline_mode_check.setChecked(True)
    dlg.eula_check.setChecked(True)
    assert dlg.create_button.isEnabled() is True

    req = dlg.build_request()
    assert req.name == "My New SMP"
    assert req.offline_mode is True
    assert req.eula_accepted is True
    svc.cleanup()
