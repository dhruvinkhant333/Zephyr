"""Accessible Import Existing Server dialog for universal Zephyr profiles."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from zephyr.core.java_runtime import detect_server_jars
from zephyr.core.profiles import inspect_server_directory
from zephyr.models.profile import (
    ServerDirInspection,
    ServerProfile,
    slugify_profile_id,
    validate_server_jar,
    validate_service_unit,
    validate_timer_unit,
)
from zephyr.models.runtime import JvmPreset
from zephyr.ui.components.cards import InfoBanner


class ImportServerDialog(QDialog):
    """Lets users import any local Minecraft server folder as a validated ServerProfile."""

    def __init__(
        self,
        existing_ids: frozenset[str] = frozenset(),
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Import Existing Server — Zephyr")
        self.setMinimumWidth(520)
        self._existing_ids = set(existing_ids)
        self._created_profile: ServerProfile | None = None
        self._last_inspection: ServerDirInspection | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 16)
        layout.setSpacing(12)

        intro = QLabel(
            "Select an existing local Minecraft server folder. Zephyr inspects "
            "filenames and allowlisted non-secret keys only (auth secret files are never opened)."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        self.dir_edit = QLineEdit()
        self.dir_edit.setPlaceholderText("/path/to/minecraft-server")
        self.dir_edit.setAccessibleName("Server directory path")
        self.dir_edit.setAccessibleDescription(
            "Path to an existing local Minecraft server directory to inspect and import."
        )
        self.browse_button = QPushButton("Browse...")
        self.browse_button.setAccessibleName("Browse server directory")
        self.browse_button.setAccessibleDescription(
            "Open a folder picker to select an existing local Minecraft server directory."
        )
        self.browse_button.clicked.connect(self._browse_dir)
        self.inspect_button = QPushButton("Inspect")
        self.inspect_button.setAccessibleName("Inspect server directory")
        self.inspect_button.setAccessibleDescription(
            "Run read-only inspection to detect port, world layout, and loader hints."
        )
        self.inspect_button.clicked.connect(self.inspect_current_dir)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(self.browse_button)
        dir_row.addWidget(self.inspect_button)
        layout.addLayout(dir_row)

        self.inspection_banner = InfoBanner(
            "Choose a server folder and click Inspect to auto-fill defaults.",
            "info",
        )
        layout.addWidget(self.inspection_banner)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Friends SMP 1.21")
        self.name_edit.setAccessibleName("Profile display name")
        self.name_edit.setAccessibleDescription(
            "Friendly name shown in the sidebar server selector."
        )

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(25565)
        self.port_spin.setAccessibleName("Server port")
        self.port_spin.setAccessibleDescription(
            "Minecraft game TCP port for listener checks and join addresses."
        )

        self.jar_combo = QComboBox()
        self.jar_combo.setEditable(True)
        self.jar_combo.setAccessibleName("Server JAR file")
        self.jar_combo.setAccessibleDescription(
            "Relative filename of the Minecraft server JAR inside the server folder."
        )
        self.jar_combo.lineEdit().setPlaceholderText("e.g. fabric-server-launch.jar or server.jar")

        self.ram_cap_combo = QComboBox()
        self.ram_cap_combo.setAccessibleName("Server RAM limit")
        self.ram_cap_combo.setAccessibleDescription(
            "Maximum heap RAM allocated to the managed Java Minecraft server."
        )
        for mib in (2048, 3072, 4096, 6144, 8192):
            self.ram_cap_combo.addItem(f"{mib // 1024} GiB", mib)
        self.ram_cap_combo.setCurrentIndex(2)  # 4 GiB default

        self.jvm_preset_combo = QComboBox()
        self.jvm_preset_combo.setAccessibleName("JVM tuning preset")
        self.jvm_preset_combo.setAccessibleDescription(
            "Garbage collector and memory preset for running this managed Java server."
        )
        self.jvm_preset_combo.addItem("Host+Play ZGC (Recommended)", "host_play_zgc")
        self.jvm_preset_combo.addItem("Aikar G1GC", "aikar_g1gc")
        self.jvm_preset_combo.addItem("Minimal", "minimal")

        self.backup_dir_edit = QLineEdit()
        self.backup_dir_edit.setPlaceholderText("Optional backup folder path")
        self.backup_dir_edit.setAccessibleName("Backup directory path")
        self.backup_dir_edit.setAccessibleDescription(
            "Optional local directory containing backup snapshots for this server."
        )
        self.browse_backup_button = QPushButton("Browse...")
        self.browse_backup_button.setAccessibleName("Browse backup directory")
        self.browse_backup_button.setAccessibleDescription(
            "Open a folder picker to select an optional backup snapshot directory for this server."
        )
        self.browse_backup_button.clicked.connect(self._browse_backup_dir)
        backup_dir_row = QHBoxLayout()
        backup_dir_row.setContentsMargins(0, 0, 0, 0)
        backup_dir_row.setSpacing(8)
        backup_dir_row.addWidget(self.backup_dir_edit, 1)
        backup_dir_row.addWidget(self.browse_backup_button)

        self.systemd_unit_edit = QLineEdit()
        self.systemd_unit_edit.setPlaceholderText("Optional, e.g. my-mc.service")
        self.systemd_unit_edit.setAccessibleName("Optional systemd service unit")
        self.systemd_unit_edit.setAccessibleDescription(
            "Leave blank to launch and manage the Java server process directly from Zephyr."
        )
        self.systemd_unit_edit.textChanged.connect(self._update_mode_note)

        self.backup_timer_edit = QLineEdit()
        self.backup_timer_edit.setPlaceholderText("Optional, e.g. my-backup.timer")
        self.backup_timer_edit.setAccessibleName("Optional backup timer unit")
        self.backup_timer_edit.setAccessibleDescription(
            "Optional systemd --user .timer unit name for backup schedule monitoring."
        )

        self.backup_service_edit = QLineEdit()
        self.backup_service_edit.setPlaceholderText("Optional, e.g. my-backup.service")
        self.backup_service_edit.setAccessibleName("Optional backup service unit")
        self.backup_service_edit.setAccessibleDescription(
            "Optional systemd --user .service unit name for backup history and trigger."
        )

        form.addRow("Display Name", self.name_edit)
        form.addRow("Port", self.port_spin)
        form.addRow("Server JAR", self.jar_combo)
        form.addRow("Max RAM", self.ram_cap_combo)
        form.addRow("JVM Preset", self.jvm_preset_combo)
        form.addRow("Backup Folder", backup_dir_row)
        form.addRow("systemd Unit (optional)", self.systemd_unit_edit)
        form.addRow("Backup Timer (optional)", self.backup_timer_edit)
        form.addRow("Backup Service (optional)", self.backup_service_edit)
        layout.addLayout(form)
        self._form = form

        self.mode_note_label = QLabel(
            "Direct managed Java mode: Zephyr will launch and manage this server directly "
            "with auto-detected Java, Host+Play JVM tuning, and a live redacted console."
        )
        self.mode_note_label.setObjectName("muted")
        self.mode_note_label.setWordWrap(True)
        layout.addWidget(self.mode_note_label)

        footer = QHBoxLayout()
        footer.addStretch()
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setAccessibleName("Cancel import server")
        self.cancel_button.setAccessibleDescription("Close dialog without importing a server.")
        self.cancel_button.clicked.connect(self.reject)
        self.import_button = QPushButton("Import Server")
        self.import_button.setProperty("variant", "primary")
        self.import_button.setAccessibleName("Confirm import server")
        self.import_button.setAccessibleDescription("Validate and save the new server profile.")
        self.import_button.clicked.connect(self._on_import_clicked)
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.import_button)
        layout.addLayout(footer)

    @property
    def created_profile(self) -> ServerProfile | None:
        return self._created_profile

    def _browse_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Minecraft Server Folder", str(Path.home())
        )
        if chosen:
            self.dir_edit.setText(chosen)
            self.inspect_current_dir()

    def _browse_backup_dir(self) -> None:
        start_dir = self.backup_dir_edit.text().strip() or self.dir_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(
            self, "Select Backup Snapshots Folder", start_dir
        )
        if chosen:
            self.backup_dir_edit.setText(chosen)

    def _update_mode_note(self) -> None:
        is_systemd = bool(self.systemd_unit_edit.text().strip())
        for widget in (self.jar_combo, self.ram_cap_combo, self.jvm_preset_combo):
            self._form.setRowVisible(widget, not is_systemd)
        if is_systemd:
            self.mode_note_label.setText(
                "systemd --user mode: full start/stop/restart lifecycle controls enabled for this unit."
            )
        else:
            self.mode_note_label.setText(
                "Direct managed Java mode: Zephyr will launch and manage this server directly "
                "with auto-detected Java, Host+Play JVM tuning, and a live redacted console."
            )

    def inspect_current_dir(self) -> ServerDirInspection:
        raw_dir = self.dir_edit.text().strip()
        info = inspect_server_directory(Path(raw_dir))
        self._last_inspection = info
        if not info.exists:
            self.inspection_banner.set_message(info.error or "Folder unavailable.", "warning")
            return info

        detected_jars = detect_server_jars(Path(raw_dir))
        current_jar = self.jar_combo.currentText().strip()
        self.jar_combo.clear()
        for jar in detected_jars:
            self.jar_combo.addItem(jar)
        if current_jar and current_jar in detected_jars:
            self.jar_combo.setCurrentText(current_jar)
        elif detected_jars:
            self.jar_combo.setCurrentIndex(0)

        parts = [f"Loader: {info.loader_hint}"]
        parts.append(
            f"World: {info.world_layout}" if info.has_world else "World: not found"
        )
        parts.append(
            f"server.properties: {'found' if info.has_server_properties else 'missing'}"
        )
        if detected_jars:
            parts.append(f"JAR: {detected_jars[0]}")
        if info.online_mode is False:
            parts.append("online-mode=false")
        elif info.online_mode is True:
            parts.append("online-mode=true")
        self.inspection_banner.set_message(" · ".join(parts), "success")

        if not self.name_edit.text().strip():
            self.name_edit.setText(info.suggested_name)
        if info.server_port is not None:
            self.port_spin.setValue(info.server_port)
        return info

    def _unique_profile_id(self, name: str) -> str:
        base = slugify_profile_id(name)
        if base not in self._existing_ids:
            return base
        for idx in range(2, 1000):
            candidate = f"{base[:58]}-{idx}"
            if candidate not in self._existing_ids:
                return candidate
        return f"{base[:50]}-alt"

    def build_profile(self) -> ServerProfile:
        server_dir = self.dir_edit.text().strip()
        if not server_dir:
            raise ValueError("Please select a server directory.")
        info = inspect_server_directory(Path(server_dir))
        if not info.exists:
            raise ValueError(info.error or "Server directory does not exist.")

        name = self.name_edit.text().strip() or info.suggested_name
        unit = validate_service_unit(self.systemd_unit_edit.text(), allow_empty=True)
        b_timer = validate_timer_unit(self.backup_timer_edit.text(), allow_empty=True)
        b_svc = validate_service_unit(self.backup_service_edit.text(), allow_empty=True)
        runner_mode = "systemd_user" if unit else "managed_process"

        jar_name = ""
        max_ram_mib = 4096
        min_ram_mib = 1024
        jvm_preset: JvmPreset = "host_play_zgc"
        if runner_mode == "managed_process":
            jar_name = validate_server_jar(self.jar_combo.currentText())
            max_ram_mib = int(self.ram_cap_combo.currentData() or 4096)
            min_ram_mib = min(1024, max_ram_mib)
            raw_preset = str(self.jvm_preset_combo.currentData() or "host_play_zgc")
            if raw_preset == "aikar_g1gc":
                jvm_preset = "aikar_g1gc"
            elif raw_preset == "minimal":
                jvm_preset = "minimal"
            else:
                jvm_preset = "host_play_zgc"

        return ServerProfile(
            profile_id=self._unique_profile_id(name),
            name=name,
            server_dir=str(Path(server_dir)),
            backup_dir=self.backup_dir_edit.text().strip(),
            runner_mode=runner_mode,
            systemd_unit=unit,
            backup_timer=b_timer,
            backup_service=b_svc,
            port=self.port_spin.value(),
            server_jar=jar_name,
            min_ram_mib=min_ram_mib,
            max_ram_mib=max_ram_mib,
            jvm_preset=jvm_preset,
        )

    def _on_import_clicked(self) -> None:
        try:
            profile = self.build_profile()
        except ValueError as exc:
            QMessageBox.warning(self, "Zephyr", str(exc))
            return
        self._created_profile = profile
        self.accept()
