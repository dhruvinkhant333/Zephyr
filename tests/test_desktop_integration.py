from pathlib import Path
import os
import shutil
import subprocess

from zephyr import APP_ID, __version__
from zephyr.app import configure_application, resolve_app_icon, resolve_app_icon_path


def test_app_version_and_desktop_metadata(qapp):
    assert __version__ == "1.1.0"
    assert APP_ID == "io.github.dhruvinkhant333.Zephyr"

    icon = configure_application(qapp)
    assert qapp.desktopFileName() == APP_ID
    assert qapp.applicationName() == "Zephyr"
    assert qapp.organizationName() == "Zephyr"
    assert qapp.applicationVersion() == "1.1.0"
    assert not icon.isNull()
    assert not resolve_app_icon().isNull()


def test_frozen_meipass_icon_resolution_and_missing_safety(tmp_path, monkeypatch):
    import sys

    frozen_icon = tmp_path / "zephyr" / "assets" / f"{APP_ID}.svg"
    frozen_icon.parent.mkdir(parents=True)
    frozen_icon.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")

    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resolve_app_icon_path() == frozen_icon

    # Missing _MEIPASS asset gracefully falls back without crashing.
    empty_tmp = tmp_path / "empty"
    empty_tmp.mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(empty_tmp), raising=False)
    fallback = resolve_app_icon_path()
    assert fallback is None or fallback.is_file()
    assert resolve_app_icon() is not None


def test_import_server_dialog_has_backup_folder_browse(qapp, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog
    from zephyr.ui.components.profile_dialog import ImportServerDialog

    srv = tmp_path / "my-server"
    srv.mkdir()
    (srv / "server.jar").write_bytes(b"fake")
    backups = tmp_path / "my-backups"
    backups.mkdir()

    dlg = ImportServerDialog()
    dlg.dir_edit.setText(str(srv))
    assert hasattr(dlg, "browse_backup_button")
    monkeypatch.setattr(
        QFileDialog,
        "getExistingDirectory",
        lambda *_args, **_kwargs: str(backups),
    )
    dlg.browse_backup_button.click()
    assert dlg.backup_dir_edit.text() == str(backups)
    profile = dlg.build_profile()
    assert profile.backup_dir == str(backups)


def test_appimage_packaging_files_exist():
    root = Path(__file__).resolve().parents[1]
    spec = root / "packaging" / "zephyr.spec"
    script = root / "packaging" / "build-appimage.sh"
    workflow = root / ".github" / "workflows" / "appimage.yml"
    assert spec.is_file()
    assert script.is_file()
    assert workflow.is_file()
    spec_text = spec.read_text(encoding="utf-8")
    assert "PySide6.QtWebEngineCore" in spec_text
    assert "io.github.dhruvinkhant333.Zephyr.svg" in spec_text


def test_checkbox_indicator_stylesheet_rules():
    from zephyr.ui.styles.theme import build_stylesheet

    for theme_name in ("obsidian", "slate"):
        css = build_stylesheet(theme_name)
        assert "QCheckBox::indicator" in css
        assert "QCheckBox::indicator:unchecked" in css
        assert "QCheckBox::indicator:unchecked:hover" in css
        assert "QCheckBox::indicator:checked" in css
        assert "QCheckBox::indicator:disabled" in css
        assert "width: 16px;" in css
        assert "height: 16px;" in css


def test_packaging_files_exist_and_desktop_entry_validates():
    root = Path(__file__).resolve().parents[1]
    desktop = root / "packaging" / f"{APP_ID}.desktop"
    metainfo = root / "packaging" / f"{APP_ID}.metainfo.xml"
    icon = root / "src" / "zephyr" / "assets" / f"{APP_ID}.svg"

    assert desktop.is_file()
    assert metainfo.is_file()
    assert icon.is_file()

    content = desktop.read_text(encoding="utf-8")
    assert "Name=Zephyr" in content
    assert "Exec=zephyr" in content
    assert f"Icon={APP_ID}" in content
    assert f"StartupWMClass={APP_ID}" in content

    validator = shutil.which("desktop-file-validate")
    if validator:
        res = subprocess.run(
            [validator, str(desktop)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr


def test_install_and_uninstall_desktop_scripts_preserve_unrelated_files(tmp_path):
    root = Path(__file__).resolve().parents[1]
    install_script = root / "scripts" / "install-desktop.sh"
    uninstall_script = root / "scripts" / "uninstall-desktop.sh"

    apps_dir = tmp_path / "applications"
    apps_dir.mkdir(parents=True)
    unrelated = apps_dir / "unrelated-app.desktop"
    unrelated.write_text("[Desktop Entry]\nName=Other\n", encoding="utf-8")
    legacy_line = next(
        line
        for line in install_script.read_text(encoding="utf-8").splitlines()
        if line.startswith("LEGACY_APP_ID=")
    )
    legacy_id = legacy_line.split("=", 1)[1].strip().strip('"')
    legacy_desktop = apps_dir / f"{legacy_id}.desktop"
    legacy_desktop.write_text("[Desktop Entry]\nName=Old\n", encoding="utf-8")

    env = dict(os.environ, XDG_DATA_HOME=str(tmp_path))
    ins = subprocess.run(
        [str(install_script)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ins.returncode == 0, ins.stderr
    assert not legacy_desktop.exists()

    installed_desktop = apps_dir / f"{APP_ID}.desktop"
    installed_icon = (
        tmp_path / "icons" / "hicolor" / "scalable" / "apps" / f"{APP_ID}.svg"
    )
    installed_meta = tmp_path / "metainfo" / f"{APP_ID}.metainfo.xml"
    assert installed_desktop.is_file()
    assert installed_icon.is_file()
    assert installed_meta.is_file()

    unins = subprocess.run(
        [str(uninstall_script)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert unins.returncode == 0, unins.stderr

    assert not installed_desktop.exists()
    assert not installed_icon.exists()
    assert not installed_meta.exists()
    assert unrelated.is_file()
