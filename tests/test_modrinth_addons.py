"""Offline tests for curated Modrinth v2 add-on checks, SHA-512 installs, safe removal, and AddonsDialog."""

import hashlib
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from leoworld_control_center.core.downloads import write_bytes_verified_atomic
from leoworld_control_center.core.modrinth_addons import (
    CURATED_ADDON_MAP,
    CURATED_ADDONS,
    ModrinthAddonService,
    install_addon_sync,
    query_curated_addons_sync,
    remove_addon_jar_safe,
)
from leoworld_control_center.models.provisioning import DownloadArtifact, InstalledAddonStatus
from leoworld_control_center.ui.components.addons_dialog import AddonsDialog


def _modrinth_payload(filename: str, data: bytes, version_number: str = "1.0.0"):
    return [
        {
            "version_number": version_number,
            "files": [
                {
                    "primary": True,
                    "filename": filename,
                    "url": f"https://cdn.modrinth.com/data/{filename}",
                    "size": len(data),
                    "hashes": {"sha512": hashlib.sha512(data).hexdigest()},
                }
            ],
        }
    ]


def test_curated_allowlist_contains_exact_six_essentials():
    assert {s.slug for s in CURATED_ADDONS} == {
        "lithium",
        "ferrite-core",
        "geyser",
        "floodgate",
        "easyauth",
        "skinsrestorer",
    }


def test_fabric_installs_to_mods_paper_to_plugins_and_vanilla_incompatible(tmp_path):
    # Fabric server
    fabric_dir = tmp_path / "fabric"
    (fabric_dir / "mods").mkdir(parents=True)
    (fabric_dir / "fabric-server-launch.jar").write_bytes(b"jar")
    lithium_bytes = b"lithium-jar-content"

    def fake_fetch(url):
        if "/lithium/" in url:
            return _modrinth_payload("lithium-fabric-0.14.jar", lithium_bytes, "0.14")
        return []

    loader, statuses = query_curated_addons_sync(
        fabric_dir, mc_version="1.21.4", fetcher=fake_fetch
    )
    assert loader == "fabric"
    lithium = next(s for s in statuses if s.spec.slug == "lithium")
    assert lithium.compatible is True
    dest = install_addon_sync(
        fabric_dir,
        lithium,
        loader,
        downloader=lambda art, dst, _c, _p: write_bytes_verified_atomic(lithium_bytes, dst, art),
    )
    assert dest == fabric_dir / "mods" / "lithium-fabric-0.14.jar"
    assert dest.is_file()

    # Paper server: Geyser -> plugins/, Lithium -> incompatible
    paper_dir = tmp_path / "paper"
    (paper_dir / "plugins").mkdir(parents=True)
    (paper_dir / "paper-1.21.4.jar").write_bytes(b"jar")
    geyser_bytes = b"geyser-paper-jar"

    def fake_paper_fetch(url):
        if "/geyser/" in url:
            return _modrinth_payload("Geyser-Spigot.jar", geyser_bytes, "2.5.0")
        return []

    p_loader, p_statuses = query_curated_addons_sync(
        paper_dir, mc_version="1.21.4", fetcher=fake_paper_fetch
    )
    assert p_loader == "paper"
    p_lithium = next(s for s in p_statuses if s.spec.slug == "lithium")
    assert p_lithium.compatible is False
    p_geyser = next(s for s in p_statuses if s.spec.slug == "geyser")
    assert p_geyser.compatible is True
    p_dest = install_addon_sync(
        paper_dir,
        p_geyser,
        p_loader,
        downloader=lambda art, dst, _c, _p: write_bytes_verified_atomic(geyser_bytes, dst, art),
    )
    assert p_dest == paper_dir / "plugins" / "Geyser-Spigot.jar"

    # Vanilla server: all 6 cleanly marked incompatible
    vanilla_dir = tmp_path / "vanilla"
    vanilla_dir.mkdir()
    (vanilla_dir / "server.jar").write_bytes(b"jar")
    v_loader, v_statuses = query_curated_addons_sync(
        vanilla_dir, mc_version="1.21.4", fetcher=lambda _u: []
    )
    assert v_loader == "vanilla"
    assert all(not s.compatible for s in v_statuses)


def test_sha512_mismatch_rejected_and_safe_remove_blocks_traversal(tmp_path):
    fabric_dir = tmp_path / "fabric"
    mods = fabric_dir / "mods"
    mods.mkdir(parents=True)
    bad_status = InstalledAddonStatus(
        spec=CURATED_ADDON_MAP["lithium"],
        compatible=True,
        artifact=DownloadArtifact(
            url="https://cdn.modrinth.com/data/lithium.jar",
            filename="lithium-1.0.jar",
            sha512=hashlib.sha512(b"expected").hexdigest(),
        ),
    )
    with pytest.raises(ValueError, match="SHA512 checksum mismatch"):
        install_addon_sync(
            fabric_dir,
            bad_status,
            "fabric",
            downloader=lambda art, dst, _c, _p: write_bytes_verified_atomic(b"tampered", dst, art),
        )
    assert not (mods / "lithium-1.0.jar").exists()

    # Create legitimate JAR and test removal + traversal guards
    real_jar = mods / "lithium-fabric-1.0.jar"
    real_jar.write_bytes(b"ok")
    with pytest.raises(ValueError):
        remove_addon_jar_safe(fabric_dir, CURATED_ADDON_MAP["lithium"], "fabric", "../evil.jar")
    with pytest.raises(ValueError):
        remove_addon_jar_safe(fabric_dir, CURATED_ADDON_MAP["lithium"], "fabric", "other-mod.jar")

    removed = remove_addon_jar_safe(
        fabric_dir, CURATED_ADDON_MAP["lithium"], "fabric", "lithium-fabric-1.0.jar"
    )
    assert removed == real_jar
    assert not real_jar.exists()


def test_addons_dialog_renders_curated_groups_headlessly(tmp_path):
    _app = QApplication.instance() or QApplication([])
    svc = ModrinthAddonService(fetcher=lambda _u: [])
    dlg_simple = AddonsDialog(
        svc, tmp_path, mc_version="1.21.4", advanced_mode=False, auto_query=False
    )
    assert "Boosters & Add-ons" in dlg_simple.windowTitle()
    dlg_simple.set_addon_items(
        "fabric",
        [
            InstalledAddonStatus(
                spec=CURATED_ADDON_MAP["lithium"],
                installed_filename="lithium-0.14.jar",
                compatible=True,
            ),
            InstalledAddonStatus(
                spec=CURATED_ADDON_MAP["geyser"],
                available_version="2.5.0",
                compatible=True,
                artifact=DownloadArtifact(
                    url="https://cdn.modrinth.com/data/geyser.jar",
                    filename="geyser.jar",
                    sha512="a" * 128,
                ),
            ),
            InstalledAddonStatus(
                spec=CURATED_ADDON_MAP["easyauth"],
                compatible=False,
                note="No build found.",
            ),
        ],
    )

    dlg_adv = AddonsDialog(
        svc, tmp_path, mc_version="1.21.4", advanced_mode=True, auto_query=False
    )
    assert "Modrinth Essentials" in dlg_adv.windowTitle()
    svc.cleanup()
