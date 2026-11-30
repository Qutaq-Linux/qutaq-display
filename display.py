#!/usr/bin/env python3

import copy
import json
import os
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import (
    QLibraryInfo,
    QLocale,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    QTranslator,
    pyqtSignal,
)

from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QPainter,
    QPen,
)

from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGraphicsItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QGroupBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStyle,
    QVBoxLayout,
    QWidget,
)


CONFIG_HOME = Path(
    os.environ.get("XDG_CONFIG_HOME")
    or Path.home() / ".config"
)

CONFIG_PATH = (
    CONFIG_HOME / "qutaq-display" / "display.json"
)


# ============================================================
# Translations
# ============================================================

def install_translations(app):
    locale = QLocale.system()
    translators = []

    qt_translator = QTranslator(app)

    qt_path = QLibraryInfo.path(
        QLibraryInfo.LibraryPath.TranslationsPath
    )

    if qt_translator.load(
        locale, "qtbase", "_", qt_path
    ):
        app.installTranslator(qt_translator)
        translators.append(qt_translator)

    translator = QTranslator(app)

    directories = [
        Path(__file__).resolve().parent / "translations",
        Path(sys.prefix) / "share/qutaq-display/translations",
        Path("/usr/local/share/qutaq-display/translations"),
        Path("/usr/share/qutaq-display/translations"),
    ]

    for directory in directories:
        if translator.load(
            locale,
            "display",
            "_",
            str(directory)
        ):
            app.installTranslator(translator)
            translators.append(translator)
            break

    return translators


# ============================================================
# Application icon
# ============================================================

def get_display_icon(app):
    for name in (
        "preferences-desktop-display",
        "video-display",
        "display",
        "computer",
    ):
        icon = QIcon.fromTheme(name)

        if not icon.isNull():
            return icon

    return app.style().standardIcon(
        QStyle.StandardPixmap.SP_ComputerIcon
    )


# ============================================================
# wlr-randr backend
# ============================================================

def run_randr(arguments):
    result = subprocess.run(
        ["wlr-randr", *arguments],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    if result.returncode != 0:
        raise RuntimeError(
            result.stderr.strip()
            or result.stdout.strip()
            or "wlr-randr failed"
        )

    return result.stdout


def get_outputs():
    data = json.loads(
        run_randr(["--json"])
    )

    if isinstance(data, dict):
        data = data.get("outputs", [])

    if not isinstance(data, list):
        raise RuntimeError(
            "Invalid wlr-randr JSON output"
        )

    return data


def mode_command(mode):
    width = mode["width"]
    height = mode["height"]

    # Refresh rate is already in Hz.
    refresh = float(
        mode.get("refresh") or 0
    )

    if refresh > 0:
        return (
            f"{width}x{height}"
            f"@{refresh:.3f}Hz"
        )

    return f"{width}x{height}"


def current_mode(output):
    modes = output.get("modes", [])

    for mode in modes:
        if mode.get("current", False):
            return mode

    for mode in modes:
        if mode.get("preferred", False):
            return mode

    return modes[0] if modes else None


def output_settings(output):
    position = output.get("position") or {}
    mode = current_mode(output)

    return {
        "name": output["name"],
        "enabled": output.get("enabled", False),
        "mode": mode_command(mode) if mode else "",
        "scale": output.get("scale") or 1.0,
        "transform": output.get("transform") or "normal",
        "x": position.get("x", 0),
        "y": position.get("y", 0),
    }


def snapshot_outputs(outputs):
    return [
        output_settings(output)
        for output in outputs
    ]


def build_arguments(settings):
    arguments = []

    for output in settings:
        arguments.extend([
            "--output",
            output["name"],
        ])

        if not output["enabled"]:
            arguments.append("--off")
            continue

        arguments.append("--on")

        if output.get("mode"):
            arguments.extend([
                "--mode",
                output["mode"],
            ])

        arguments.extend([
            "--scale",
            str(output["scale"]),

            "--transform",
            output["transform"],

            "--pos",
            f'{output["x"]},{output["y"]}',
        ])

    return arguments


def apply_configuration(settings):
    if not any(
        output["enabled"]
        for output in settings
    ):
        raise RuntimeError(
            "At least one display must be enabled"
        )

    run_randr(
        build_arguments(settings)
    )


# ============================================================
# Configuration
# ============================================================

def save_configuration(settings):
    CONFIG_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary = CONFIG_PATH.with_suffix(".tmp")

    temporary.write_text(
        json.dumps(
            settings,
            indent=4,
            ensure_ascii=False
        ) + "\n",
        encoding="utf-8"
    )

    temporary.replace(CONFIG_PATH)


def restore_configuration():
    if not CONFIG_PATH.exists():
        return

    saved = json.loads(
        CONFIG_PATH.read_text(
            encoding="utf-8"
        )
    )

    current = snapshot_outputs(
        get_outputs()
    )

    saved_by_name = {
        output["name"]: output
        for output in saved
    }

    for index, output in enumerate(current):
        name = output["name"]

        if name in saved_by_name:
            current[index] = saved_by_name[name]

    if current and any(
        output["enabled"]
        for output in current
    ):
        apply_configuration(current)


def get_mode_size(settings):
    mode = settings.get("mode", "")

    try:
        resolution = mode.split("@")[0]
        width, height = resolution.split("x")

        return int(width), int(height)

    except (ValueError, AttributeError):
        return 1920, 1080


def get_logical_size(settings):
    width, height = get_mode_size(settings)

    transform = settings.get(
        "transform", "normal"
    )

    if transform in (
        "90",
        "270",
        "flipped-90",
        "flipped-270",
    ):
        width, height = height, width

    scale = max(
        float(settings.get("scale") or 1),
        0.01
    )

    return (
        width / scale,
        height / scale
    )


# ============================================================
# Monitor graphics item
# ============================================================

class MonitorItem(QGraphicsRectItem):
    def __init__(
        self,
        name,
        settings,
        preview
    ):
        super().__init__()

        self.name = name
        self.preview = preview
        self.settings = settings

        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
        )

        self.setCursor(
            Qt.CursorShape.OpenHandCursor
        )

        self.name_text = QGraphicsSimpleTextItem(
            name,
            self
        )

        self.resolution_text = QGraphicsSimpleTextItem(
            "",
            self
        )

        self.name_text.setAcceptedMouseButtons(
            Qt.MouseButton.NoButton
        )

        self.resolution_text.setAcceptedMouseButtons(
            Qt.MouseButton.NoButton
        )

        self.name_text.setBrush(
            QBrush(QColor("#ffffff"))
        )

        self.resolution_text.setBrush(
            QBrush(QColor("#ffffff"))
        )

        self.update_geometry()
        self.update_color()

    def update_geometry(self):
        width, height = get_logical_size(
            self.settings
        )

        physical_width, physical_height = (
            get_mode_size(self.settings)
        )

        self.setRect(
            0,
            0,
            width,
            height
        )

        self.setPos(
            float(self.settings["x"]),
            float(self.settings["y"])
        )

        font_size = max(
            12,
            int(min(width, height) * 0.10)
        )

        name_font = QFont()
        name_font.setPixelSize(font_size)
        name_font.setBold(True)

        self.name_text.setFont(name_font)

        resolution_font = QFont()

        resolution_font.setPixelSize(
            max(10, int(font_size * 0.65))
        )

        self.resolution_text.setFont(
            resolution_font
        )

        self.resolution_text.setText(
            f"{physical_width} × {physical_height}"
        )

        name_rect = self.name_text.boundingRect()

        resolution_rect = (
            self.resolution_text.boundingRect()
        )

        total_height = (
            name_rect.height()
            + resolution_rect.height()
        )

        start_y = (
            height - total_height
        ) / 2

        self.name_text.setPos(
            (width - name_rect.width()) / 2,
            start_y
        )

        self.resolution_text.setPos(
            (width - resolution_rect.width()) / 2,
            start_y + name_rect.height()
        )

        self.update_color()

    def update_color(self):
        enabled = self.settings.get(
            "enabled", True
        )

        if not enabled:
            background = QColor("#555555")
            border = QColor("#777777")

        elif self.isSelected():
            background = QColor("#3979b9")
            border = QColor("#20578e")

        else:
            background = QColor("#858b94")
            border = QColor("#656b72")

        self.setBrush(
            QBrush(background)
        )

        pen = QPen(border)
        pen.setWidth(2)
        pen.setCosmetic(True)

        self.setPen(pen)

        self.setOpacity(
            1.0 if enabled else 0.65
        )

        self.setZValue(
            10 if self.isSelected() else 0
        )

    def itemChange(self, change, value):
        result = super().itemChange(
            change, value
        )

        if change == (
            QGraphicsItem.GraphicsItemChange
            .ItemSelectedHasChanged
        ):
            self.update_color()

        return result

    def mousePressEvent(self, event):
        super().mousePressEvent(event)

        self.setCursor(
            Qt.CursorShape.ClosedHandCursor
        )

        self.preview.monitorSelected.emit(
            self.name
        )

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)

        self.setCursor(
            Qt.CursorShape.OpenHandCursor
        )

        position = self.pos()

        x = round(position.x())
        y = round(position.y())

        self.preview.monitorMoved.emit(
            self.name,
            x,
            y
        )


# ============================================================
# Monitor preview widget
# ============================================================

class MonitorPreview(QGraphicsView):
    monitorSelected = pyqtSignal(str)

    monitorMoved = pyqtSignal(
        str, int, int
    )

    def __init__(self, parent=None):
        super().__init__(parent)

        self.graphics_scene = QGraphicsScene(self)

        self.setScene(
            self.graphics_scene
        )

        self.monitor_items = {}

        self.setMinimumHeight(200)
        self.setMaximumHeight(240)

        self.setRenderHint(
            QPainter.RenderHint.Antialiasing
        )

        self.setRenderHint(
            QPainter.RenderHint.TextAntialiasing
        )

        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )

        self.setAlignment(
            Qt.AlignmentFlag.AlignCenter
        )

        self.setDragMode(
            QGraphicsView.DragMode.NoDrag
        )

        self.setBackgroundBrush(
            self.palette().base()
        )

    def set_monitors(
        self,
        settings,
        selected=None
    ):
        self.monitor_items.clear()
        self.graphics_scene.clear()

        for name, config in settings.items():
            item = MonitorItem(
                name,
                config,
                self
            )

            self.graphics_scene.addItem(item)

            self.monitor_items[name] = item

        self.select_monitor(selected)
        self.fit_monitors()

    def select_monitor(self, name):
        for item_name, item in (
            self.monitor_items.items()
        ):
            item.setSelected(
                item_name == name
            )

            item.update_color()

    def update_monitor(
        self,
        name,
        settings,
        refit=True
    ):
        item = self.monitor_items.get(name)

        if item is None:
            return

        item.settings = settings
        item.update_geometry()

        if refit:
            self.fit_monitors()

    def fit_monitors(self):
        if not self.monitor_items:
            self.graphics_scene.setSceneRect(
                QRectF(0, 0, 100, 100)
            )
            return

        rect = self.graphics_scene.itemsBoundingRect()

        margin = max(
            rect.width(),
            rect.height()
        ) * 0.10

        rect.adjust(
            -margin,
            -margin,
            margin,
            margin
        )

        self.graphics_scene.setSceneRect(rect)

        self.fitInView(
            rect,
            Qt.AspectRatioMode.KeepAspectRatio
        )

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_monitors()


# ============================================================
# Confirmation dialog
# ============================================================

class ConfirmDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.seconds = 15

        self.setWindowTitle(
            self.tr("Confirm Display Settings")
        )

        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )

        layout = QVBoxLayout(self)

        layout.setContentsMargins(
            20, 20, 20, 16
        )

        layout.setSpacing(16)

        layout.addWidget(
            QLabel(
                self.tr(
                    "Keep these display settings?"
                )
            )
        )

        self.countdown_label = QLabel()

        layout.addWidget(
            self.countdown_label
        )

        buttons = QDialogButtonBox()

        keep_button = buttons.addButton(
            self.tr("Keep Changes"),
            QDialogButtonBox.ButtonRole.AcceptRole
        )

        revert_button = buttons.addButton(
            self.tr("Revert"),
            QDialogButtonBox.ButtonRole.RejectRole
        )

        keep_button.clicked.connect(
            self.accept
        )

        revert_button.clicked.connect(
            self.reject
        )

        revert_button.setDefault(True)

        layout.addWidget(buttons)

        self.timer = QTimer(self)

        self.timer.timeout.connect(
            self.update_timer
        )

        self.finished.connect(
            lambda _: self.timer.stop()
        )

        self.update_label()
        self.timer.start(1000)

    def update_label(self):
        self.countdown_label.setText(
            self.tr(
                "Previous settings will be restored "
                "in {seconds} seconds."
            ).format(seconds=self.seconds)
        )

    def update_timer(self):
        self.seconds -= 1

        if self.seconds <= 0:
            self.timer.stop()
            self.reject()
            return

        self.update_label()


# ============================================================
# Main settings window
# ============================================================

class DisplaySettingsWindow(QWidget):
    def __init__(self):
        super().__init__()

        self.outputs = []
        self.settings = {}
        self.selected_output = None
        self.loading = False

        self.init_ui()
        self.reload_outputs()

    def init_ui(self):
        self.setWindowTitle(
            self.tr("Display Settings")
        )

        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )

        self.setWindowFlag(
            Qt.WindowType.WindowMinimizeButtonHint,
            False
        )

        self.setWindowFlag(
            Qt.WindowType.WindowMaximizeButtonHint,
            False
        )

        self.setMinimumWidth(460)

        main_layout = QVBoxLayout(self)

        main_layout.setContentsMargins(
            20, 18, 20, 16
        )

        main_layout.setSpacing(14)

        # Monitor layout preview

        self.preview = MonitorPreview()

        main_layout.addWidget(
            self.preview
        )

        # Monitor selection

        monitor_layout = QFormLayout()

        self.monitor_combo = QComboBox()

        monitor_layout.addRow(
            self.tr("Display:"),
            self.monitor_combo
        )

        main_layout.addLayout(
            monitor_layout
        )

        # Display settings

        group = QGroupBox(
            self.tr("Display Settings")
        )

        form_layout = QFormLayout(group)

        form_layout.setSpacing(12)

        form_layout.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight
            | Qt.AlignmentFlag.AlignVCenter
        )

        self.enabled_check = QCheckBox()

        form_layout.addRow(
            self.tr("Enabled:"),
            self.enabled_check
        )

        # Resolution

        self.resolution_combo = QComboBox()

        form_layout.addRow(
            self.tr("Resolution:"),
            self.resolution_combo
        )

        # Refresh rate

        self.refresh_combo = QComboBox()

        form_layout.addRow(
            self.tr("Refresh rate:"),
            self.refresh_combo
        )

        # Scale

        self.scale_spin = QDoubleSpinBox()

        self.scale_spin.setRange(25, 500)
        self.scale_spin.setSingleStep(25)
        self.scale_spin.setDecimals(2)
        self.scale_spin.setSuffix(" %")

        form_layout.addRow(
            self.tr("Scale:"),
            self.scale_spin
        )

        # Rotation

        self.rotation_combo = QComboBox()

        rotations = [
            (self.tr("Normal"), "normal"),
            ("90°", "90"),
            ("180°", "180"),
            ("270°", "270"),
            (self.tr("Flipped"), "flipped"),
            (self.tr("Flipped 90°"), "flipped-90"),
            (self.tr("Flipped 180°"), "flipped-180"),
            (self.tr("Flipped 270°"), "flipped-270"),
        ]

        for label, value in rotations:
            self.rotation_combo.addItem(
                label,
                value
            )

        form_layout.addRow(
            self.tr("Rotation:"),
            self.rotation_combo
        )

        # Position X

        self.position_x = QSpinBox()

        self.position_x.setRange(
            -32768, 32767
        )

        form_layout.addRow(
            self.tr("Position X:"),
            self.position_x
        )

        # Position Y

        self.position_y = QSpinBox()

        self.position_y.setRange(
            -32768, 32767
        )

        form_layout.addRow(
            self.tr("Position Y:"),
            self.position_y
        )

        main_layout.addWidget(group)

        # Restore configuration

        self.save_check = QCheckBox(
            self.tr(
                "Restore settings on next login"
            )
        )

        self.save_check.setChecked(
            CONFIG_PATH.exists()
        )

        main_layout.addWidget(
            self.save_check
        )

        # Refresh button

        self.refresh_button = QPushButton(
            self.tr("Refresh Displays")
        )

        self.refresh_button.setIcon(
            QIcon.fromTheme("view-refresh")
        )

        self.refresh_button.clicked.connect(
            self.reload_outputs
        )

        main_layout.addWidget(
            self.refresh_button
        )

        # Apply and Cancel buttons

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel
        )

        self.apply_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Apply
        )

        cancel_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Cancel
        )

        self.apply_button.setText(
            self.tr("Apply")
        )

        cancel_button.setText(
            self.tr("Cancel")
        )

        self.apply_button.clicked.connect(
            self.apply_settings
        )

        self.button_box.rejected.connect(
            self.close
        )

        main_layout.addWidget(
            self.button_box
        )

        # Signals

        self.monitor_combo.currentIndexChanged.connect(
            self.monitor_changed
        )

        self.resolution_combo.currentIndexChanged.connect(
            self.resolution_changed
        )

        self.refresh_combo.currentIndexChanged.connect(
            self.settings_changed
        )

        self.scale_spin.valueChanged.connect(
            self.settings_changed
        )

        self.rotation_combo.currentIndexChanged.connect(
            self.settings_changed
        )

        self.position_x.valueChanged.connect(
            self.settings_changed
        )

        self.position_y.valueChanged.connect(
            self.settings_changed
        )

        self.enabled_check.toggled.connect(
            self.enabled_changed
        )

        self.preview.monitorSelected.connect(
            self.preview_selected
        )

        self.preview.monitorMoved.connect(
            self.preview_moved
        )

    # --------------------------------------------------------
    # Load monitors
    # --------------------------------------------------------

    def reload_outputs(self):
        try:
            outputs = get_outputs()

            previous_output = self.selected_output

            self.loading = True
            self.selected_output = None

            self.outputs = outputs

            self.settings = {
                output["name"]: output_settings(output)
                for output in outputs
            }

            self.monitor_combo.clear()

            for output in outputs:
                name = output["name"]

                self.monitor_combo.addItem(
                    name,
                    name
                )

            self.preview.set_monitors(
                self.settings
            )

            self.apply_button.setEnabled(
                bool(outputs)
            )

            self.loading = False

            if outputs:
                index = self.monitor_combo.findData(
                    previous_output
                )

                if index < 0:
                    index = 0

                self.loading = True

                self.monitor_combo.setCurrentIndex(
                    index
                )

                self.loading = False

                self.monitor_changed(index)

            else:
                self.loading = True

                self.resolution_combo.clear()
                self.refresh_combo.clear()
                self.enabled_check.setChecked(False)

                self.loading = False

                self.update_controls()

            self.adjustSize()

        except Exception as error:
            self.loading = False
            self.selected_output = None

            self.outputs = []
            self.settings = {}

            self.preview.set_monitors({})

            self.apply_button.setEnabled(False)

            self.update_controls()
            self.show_error(error)

    def find_output(self, name):
        for output in self.outputs:
            if output["name"] == name:
                return output

        return None

    # --------------------------------------------------------
    # Save current UI values
    # --------------------------------------------------------

    def store_current_settings(self):
        name = self.selected_output

        if name not in self.settings:
            return

        settings = self.settings[name]

        mode = self.refresh_combo.currentData()

        settings.update({
            "enabled": self.enabled_check.isChecked(),

            "scale": (
                self.scale_spin.value() / 100
            ),

            "transform": (
                self.rotation_combo.currentData()
                or "normal"
            ),

            "x": self.position_x.value(),
            "y": self.position_y.value(),
        })

        if mode:
            settings["mode"] = mode

    # --------------------------------------------------------
    # Select monitor
    # --------------------------------------------------------

    def monitor_changed(self, index):
        if self.loading or index < 0:
            return

        self.store_current_settings()

        name = self.monitor_combo.itemData(index)

        output = self.find_output(name)

        if output is None:
            return

        self.selected_output = name

        settings = self.settings[name]

        self.loading = True

        self.enabled_check.setChecked(
            settings["enabled"]
        )

        self.scale_spin.setValue(
            settings["scale"] * 100
        )

        transform_index = (
            self.rotation_combo.findData(
                settings["transform"]
            )
        )

        self.rotation_combo.setCurrentIndex(
            max(transform_index, 0)
        )

        self.position_x.setValue(
            settings["x"]
        )

        self.position_y.setValue(
            settings["y"]
        )

        # Available resolutions

        self.resolution_combo.clear()
        self.refresh_combo.clear()

        resolutions = set()

        for mode in output.get("modes", []):
            resolutions.add((
                mode["width"],
                mode["height"],
            ))

        for width, height in sorted(
            resolutions,
            reverse=True
        ):
            self.resolution_combo.addItem(
                f"{width}x{height}",
                (width, height)
            )

        current_resolution = (
            settings["mode"].split("@")[0]
        )

        resolution_index = (
            self.resolution_combo.findText(
                current_resolution
            )
        )

        if resolution_index >= 0:
            self.resolution_combo.setCurrentIndex(
                resolution_index
            )

        self.populate_refresh_rates(
            settings["mode"]
        )

        self.loading = False

        self.preview.select_monitor(name)

        self.update_controls()

    # --------------------------------------------------------
    # Refresh rates
    # --------------------------------------------------------

    def populate_refresh_rates(
        self,
        selected_mode=None
    ):
        self.refresh_combo.clear()

        output = self.find_output(
            self.selected_output
        )

        resolution = (
            self.resolution_combo.currentData()
        )

        if not output or not resolution:
            return

        width, height = resolution

        modes = [
            mode
            for mode in output.get("modes", [])
            if mode["width"] == width
            and mode["height"] == height
        ]

        modes.sort(
            key=lambda mode: float(
                mode.get("refresh") or 0
            ),
            reverse=True
        )

        for mode in modes:
            refresh = float(
                mode.get("refresh") or 0
            )

            if refresh > 0:
                text = (
                    f"{refresh:.3f}"
                ).rstrip("0").rstrip(".")

                label = self.tr("{value} Hz").format(value=text)

            else:
                label = self.tr("Default")

            self.refresh_combo.addItem(
                label,
                mode_command(mode)
            )

        if selected_mode:
            index = self.refresh_combo.findData(
                selected_mode
            )

            if index >= 0:
                self.refresh_combo.setCurrentIndex(
                    index
                )

    def resolution_changed(self, index):
        if self.loading or index < 0:
            return

        self.loading = True

        self.populate_refresh_rates()

        self.loading = False

        self.settings_changed()

    # --------------------------------------------------------
    # Preview interaction
    # --------------------------------------------------------

    def preview_selected(self, name):
        if self.loading:
            return

        index = self.monitor_combo.findData(name)

        if index >= 0:
            self.monitor_combo.setCurrentIndex(
                index
            )

        self.preview.select_monitor(name)

    def preview_moved(self, name, x, y):
        if self.loading:
            return

        if name not in self.settings:
            return

        if not self.settings[name]["enabled"]:
            self.preview.update_monitor(
                name,
                self.settings[name]
            )
            return

        x = max(-32768, min(32767, x))
        y = max(-32768, min(32767, y))

        self.settings[name]["x"] = x
        self.settings[name]["y"] = y

        if name == self.selected_output:
            self.loading = True

            self.position_x.setValue(x)
            self.position_y.setValue(y)

            self.loading = False

        self.preview.update_monitor(
            name,
            self.settings[name]
        )

    # --------------------------------------------------------
    # Update preview when settings change
    # --------------------------------------------------------

    def settings_changed(self, *args):
        if self.loading:
            return

        name = self.selected_output

        if name not in self.settings:
            return

        self.store_current_settings()

        self.preview.update_monitor(
            name,
            self.settings[name]
        )

    def enabled_changed(self, *args):
        if self.loading:
            return

        self.update_controls()
        self.settings_changed()

    def update_controls(self):
        available = bool(
            self.selected_output
        )

        enabled = (
            available
            and self.enabled_check.isChecked()
        )

        self.enabled_check.setEnabled(
            available
        )

        for widget in (
            self.resolution_combo,
            self.refresh_combo,
            self.scale_spin,
            self.rotation_combo,
            self.position_x,
            self.position_y,
        ):
            widget.setEnabled(enabled)

    # --------------------------------------------------------
    # Apply settings
    # --------------------------------------------------------

    def apply_settings(self):
        self.store_current_settings()

        new_settings = copy.deepcopy(
            list(self.settings.values())
        )

        if not any(
            output["enabled"]
            for output in new_settings
        ):
            QMessageBox.warning(
                self,
                self.tr("Display Error"),
                self.tr(
                    "At least one display must "
                    "remain enabled."
                )
            )

            return

        old_settings = None

        try:
            old_outputs = get_outputs()

            old_settings = snapshot_outputs(
                old_outputs
            )

            old_names = {
                output["name"]
                for output in old_settings
            }

            new_names = {
                output["name"]
                for output in new_settings
            }

            if old_names != new_names:
                QMessageBox.warning(
                    self,
                    self.tr("Display Error"),
                    self.tr(
                        "Connected displays have changed. "
                        "Please refresh the display list."
                    )
                )

                self.reload_outputs()
                return

            # Test configuration before applying.

            run_randr([
                "--dryrun",
                *build_arguments(new_settings)
            ])

            apply_configuration(
                new_settings
            )

        except Exception as error:
            self.show_error(error)
            self.reload_outputs()
            return

        # Confirm configuration

        dialog = ConfirmDialog(self)

        result = dialog.exec()

        if result != QDialog.DialogCode.Accepted:
            try:
                apply_configuration(
                    old_settings
                )

            except Exception as error:
                self.show_error(
                    self.tr(
                        "Failed to restore display "
                        "settings:\n{error}"
                    ).format(error=error)
                )

            self.reload_outputs()
            return

        # Save confirmed configuration

        try:
            if self.save_check.isChecked():
                actual_settings = snapshot_outputs(
                    get_outputs()
                )

                save_configuration(
                    actual_settings
                )

            else:
                CONFIG_PATH.unlink(
                    missing_ok=True
                )

        except Exception as error:
            self.show_error(error)

        self.reload_outputs()

    def show_error(self, error):
        QMessageBox.critical(
            self,
            self.tr("Display Error"),
            self.tr(
                "Failed to configure displays:\n{error}"
            ).format(error=str(error))
        )


# ============================================================
# Main
# ============================================================

def main():
    if "--restore" in sys.argv:
        try:
            restore_configuration()
            return 0

        except Exception as error:
            print(
                f"Qutaq Display: {error}",
                file=sys.stderr
            )

            return 1

    app = QApplication(sys.argv)

    app.setApplicationName(
        "Qutaq Display"
    )

    app.setApplicationVersion(
        "0.1.0"
    )

    app.setDesktopFileName(
        "qutaq-display"
    )

    translators = install_translations(app)

    app_icon = get_display_icon(app)

    app.setWindowIcon(app_icon)

    window = DisplaySettingsWindow()

    window.setWindowIcon(app_icon)
    window.show()

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())