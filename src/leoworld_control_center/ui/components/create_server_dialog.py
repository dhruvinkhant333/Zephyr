"""Accessible 1-screen Create New Server wizard using ServerCreationService."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from leoworld_control_center.core.server_creator import (
    FALLBACK_MC_VERSIONS,
    ServerCreationService,
)
from leoworld_control_center.models.profile import ServerProfile, slugify_profile_id
from leoworld_control_center.models.provisioning import CreateServerRequest, ServerEngine
from leoworld_control_center.ui.components.cards import InfoBanner


class CreateServerDialog(QDialog):
    """Creates a new verified local managed Minecraft server (Paper / Fabric / Vanilla)."""

    server_created = Signal(object)

    def __init__(
        self,
        creation_service: ServerCreationService,
        *,
        existing_ids: frozenset[str] = frozenset(),
        default_hardware_profile: str = "laptop_host_play",
        auto_fetch_versions: bool = True,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Create New Server — Zephyr")
        self.setMinimumWidth(540)
        self._service = creation_service
        self._existing_ids = existing_ids
        self._created_profile: ServerProfile | None = None
        self._dir_edited_by_user = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)

        intro = QLabel(
            "Download a verified Paper, Fabric, or Vanilla server with safe local-first "
            "defaults (127.0.0.1 bind and optional Adoptium Java runtime)."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Friends SMP")
        self.name_edit.setAccessibleName("New server name")
        self.name_edit.setAccessibleDescription("Display name for the new server profile.")
        self.name_edit.textChanged.connect(self._on_name_changed)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(6)
        self.dir_edit = QLineEdit()
        self.dir_edit.setText(str(Path.home() / "Minecraft-Servers" / "friends-smp"))
        self.dir_edit.setAccessibleName("New server destination folder")
        self.dir_edit.setAccessibleDescription("Empty folder where the server will be created.")
        self.dir_edit.textEdited.connect(lambda _t: setattr(self, "_dir_edited_by_user", True))
        self.browse_button = QPushButton("Browse...")
        self.browse_button.setAccessibleName("Browse destination folder")
        self.browse_button.setAccessibleDescription("Choose a destination directory for the new server.")
        self.browse_button.clicked.connect(self._browse_dir)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(self.browse_button)

        self.engine_combo = QComboBox()
        self.engine_combo.setAccessibleName("Server engine")
        self.engine_combo.setAccessibleDescription("Choose Paper, Fabric, or Vanilla server software.")
        self.engine_combo.addItem("Paper (Recommended for Plugins)", "paper")
        self.engine_combo.addItem("Fabric (Best for Mods & Performance)", "fabric")
        self.engine_combo.addItem("Vanilla (Official Mojang)", "vanilla")
        self.engine_combo.currentIndexChanged.connect(self._on_engine_changed)

        self.version_combo = QComboBox()
        self.version_combo.setEditable(True)
        self.version_combo.setAccessibleName("Minecraft version")
        self.version_combo.setAccessibleDescription("Select or enter the Minecraft game version.")
        for ver in FALLBACK_MC_VERSIONS:
            self.version_combo.addItem(ver)

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(25565)
        self.port_spin.setAccessibleName("Server port")
        self.port_spin.setAccessibleDescription("TCP port for the new server.")

        self.preset_combo = QComboBox()
        self.preset_combo.setAccessibleName("Hardware preset")
        self.preset_combo.setAccessibleDescription("Choose Host+Play Laptop or Dedicated tuning defaults.")
        self.preset_combo.addItem("Host+Play Laptop (5-8 Players)", "laptop_host_play")
        self.preset_combo.addItem("Dedicated / High-Spec", "dedicated_high_spec")
        idx = self.preset_combo.findData(default_hardware_profile)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)

        self.ram_combo = QComboBox()
        self.ram_combo.setAccessibleName("Maximum RAM")
        self.ram_combo.setAccessibleDescription("Maximum JVM heap size for the new server.")
        for mib in (3072, 4096, 6144):
            self.ram_combo.addItem(f"{mib // 1024} GiB", mib)
        self.ram_combo.setCurrentIndex(1)  # 4 GiB

        self.offline_mode_check = QCheckBox(
            "Allow non-Mojang / offline launchers (sets Friends-Only lock automatically)"
        )
        self.offline_mode_check.setAccessibleName("Allow offline launchers")
        self.offline_mode_check.setAccessibleDescription(
            "Sets online-mode=false, enforce-secure-profile=false, white-list=true, and enforce-whitelist=true."
        )

        self.auto_java_check = QCheckBox(
            "Auto-download Adoptium Java runtime if a compatible version is missing"
        )
        self.auto_java_check.setChecked(True)
        self.auto_java_check.setAccessibleName("Auto-download Java runtime")
        self.auto_java_check.setAccessibleDescription(
            "Download a hash-verified Adoptium Temurin Linux JRE into Zephyr's local runtimes folder when needed."
        )

        self.eula_check = QCheckBox(
            "I agree to the Minecraft EULA (https://aka.ms/MinecraftEULA)"
        )
        self.eula_check.setChecked(False)
        self.eula_check.setAccessibleName("Accept Minecraft EULA")
        self.eula_check.setAccessibleDescription(
            "Required before creating a server and writing eula=true."
        )
        self.eula_check.toggled.connect(self._update_create_enabled)

        form.addRow("Server Name", self.name_edit)
        form.addRow("Folder", dir_row)
        form.addRow("Engine", self.engine_combo)
        form.addRow("MC Version", self.version_combo)
        form.addRow("Port", self.port_spin)
        form.addRow("Preset", self.preset_combo)
        form.addRow("RAM Cap", self.ram_combo)
        layout.addLayout(form)
        layout.addWidget(self.offline_mode_check)
        layout.addWidget(self.auto_java_check)
        layout.addWidget(self.eula_check)

        self.status_banner = InfoBanner(
            "Review settings and accept the Minecraft EULA to begin.", "info"
        )
        layout.addWidget(self.status_banner)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        footer = QHBoxLayout()
        footer.addStretch()
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setAccessibleName("Cancel server creation")
        self.cancel_button.setAccessibleDescription("Cancel creation or close the dialog.")
        self.cancel_button.clicked.connect(self._on_cancel)

        self.create_button = QPushButton("Create Server")
        self.create_button.setProperty("variant", "primary")
        self.create_button.setEnabled(False)
        self.create_button.setAccessibleName("Create new server")
        self.create_button.setAccessibleDescription(
            "Validate settings, download verified server software, and register the new profile."
        )
        self.create_button.clicked.connect(self._on_create_clicked)

        footer.addWidget(self.cancel_button)
        footer.addWidget(self.create_button)
        layout.addLayout(footer)

        self._service.versions_loaded.connect(self._on_versions_loaded)
        self._service.versions_failed.connect(self._on_versions_failed)
        self._service.progress_changed.connect(self._on_progress)
        self._service.creation_succeeded.connect(self._on_creation_succeeded)
        self._service.creation_failed.connect(self._on_creation_failed)

        if auto_fetch_versions:
            self._service.fetch_versions_async(self._selected_engine())

    @property
    def created_profile(self) -> ServerProfile | None:
        return self._created_profile

    def _selected_engine(self) -> ServerEngine:
        raw = str(self.engine_combo.currentData() or "paper")
        if raw == "fabric":
            return "fabric"
        if raw == "vanilla":
            return "vanilla"
        return "paper"

    def _on_name_changed(self, text: str) -> None:
        if not self._dir_edited_by_user:
            slug = slugify_profile_id(text or "friends-smp", fallback="new-server")
            self.dir_edit.setText(str(Path.home() / "Minecraft-Servers" / slug))

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose Destination Folder", str(Path.home() / "Minecraft-Servers")
        )
        if chosen:
            self._dir_edited_by_user = True
            self.dir_edit.setText(chosen)

    def _on_engine_changed(self) -> None:
        self._service.fetch_versions_async(self._selected_engine())

    def _on_versions_loaded(self, engine: str, versions: list[str]) -> None:
        if engine != self._selected_engine() or not versions:
            return
        current = self.version_combo.currentText().strip()
        self.version_combo.clear()
        for ver in versions[:40]:
            self.version_combo.addItem(ver)
        if current in versions[:40]:
            self.version_combo.setCurrentText(current)

    def _on_versions_failed(self, engine: str, _err: str) -> None:
        if engine == self._selected_engine():
            self.status_banner.set_message(
                "Could not fetch live versions; you can still pick or type a version manually.",
                "warning",
            )

    def _update_create_enabled(self) -> None:
        self.create_button.setEnabled(
            self.eula_check.isChecked() and not self._service.is_busy
        )

    def build_request(self) -> CreateServerRequest:
        max_ram = int(self.ram_combo.currentData() or 4096)
        min_ram = min(1024, max_ram)
        return CreateServerRequest(
            name=self.name_edit.text().strip(),
            target_dir=self.dir_edit.text().strip(),
            engine=self._selected_engine(),
            minecraft_version=self.version_combo.currentText().strip(),
            port=self.port_spin.value(),
            hardware_profile=str(self.preset_combo.currentData() or "laptop_host_play"),
            min_ram_mib=min_ram,
            max_ram_mib=max_ram,
            jvm_preset="host_play_zgc",
            offline_mode=self.offline_mode_check.isChecked(),
            eula_accepted=self.eula_check.isChecked(),
            auto_download_java=self.auto_java_check.isChecked(),
        )

    def _on_create_clicked(self) -> None:
        try:
            request = self.build_request()
        except ValueError as exc:
            QMessageBox.warning(self, "Zephyr", str(exc))
            return

        self.create_button.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.show()
        self.status_banner.set_message("Starting server setup...", "info")
        self._service.create_server_async(request, existing_ids=self._existing_ids)

    def _on_progress(self, message: str, percent: int) -> None:
        self.status_banner.set_message(message, "info")
        self.progress_bar.setValue(percent)

    def _on_creation_succeeded(self, profile: ServerProfile) -> None:
        self._created_profile = profile
        self.progress_bar.setValue(100)
        self.status_banner.set_message(f"Created {profile.name}!", "success")
        self.server_created.emit(profile)
        self.accept()

    def _on_creation_failed(self, message: str) -> None:
        self.progress_bar.hide()
        self.status_banner.set_message(message, "danger")
        self._update_create_enabled()

    def _on_cancel(self) -> None:
        if self._service.is_busy:
            self._service.cancel()
            self.status_banner.set_message("Cancelling...", "warning")
            return
        self.reject()

    def reject(self) -> None:
        if self._service.is_busy:
            self._service.cancel()
        super().reject()
