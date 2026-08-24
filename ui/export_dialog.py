"""Advanced export options and debounced in-memory size estimation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from PIL import Image
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.export import estimate_export_bytes, resample_to_dpi


PHOTO_OBJECT = "photo"
SHEET_OBJECT = "sheet"
SUPPORTED_DPI = (150, 200, 300, 600)
ESTIMATE_DEBOUNCE_MS = 250


@dataclass(frozen=True)
class AdvancedExportOptions:
    object_kind: str
    format: str
    quality: int
    dpi: int
    draw_cut_lines: bool


class AdvancedExportDialog(QDialog):
    """Collect advanced export parameters for available 300 DPI images."""

    def __init__(
        self,
        *,
        photo_image: Image.Image | None,
        photo_size_mm: tuple[float, float] | None,
        sheet_images: Mapping[bool, Image.Image] | None,
        sheet_size_mm: tuple[float, float] | None,
        cut_lines_checked: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if photo_image is None and not sheet_images:
            raise ValueError("advanced export requires at least one image")

        self._photo_image = photo_image
        self._photo_size_mm = photo_size_mm
        self._sheet_images = dict(sheet_images or {})
        self._sheet_size_mm = sheet_size_mm

        self.setWindowTitle("高级导出")
        self.setModal(True)
        self.setMinimumWidth(430)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 16)
        root.setSpacing(14)

        title = QLabel("高级导出")
        title.setObjectName("dialogTitle")
        root.addWidget(title)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.object_combo = QComboBox()
        self.object_combo.setAccessibleName("导出对象")
        if photo_image is not None and photo_size_mm is not None:
            self.object_combo.addItem("单张证件照", PHOTO_OBJECT)
        if self._sheet_images and sheet_size_mm is not None:
            self.object_combo.addItem("6 寸相纸", SHEET_OBJECT)
        sheet_index = self.object_combo.findData(SHEET_OBJECT)
        if sheet_index >= 0:
            self.object_combo.setCurrentIndex(sheet_index)
        form.addRow("导出对象", self.object_combo)

        self.format_combo = QComboBox()
        self.format_combo.setAccessibleName("导出格式")
        self.format_combo.addItems(("JPG", "PNG", "PDF"))
        form.addRow("格式", self.format_combo)

        quality_container = QWidget()
        quality_layout = QHBoxLayout(quality_container)
        quality_layout.setContentsMargins(0, 0, 0, 0)
        quality_layout.setSpacing(10)
        self.quality_slider = QSlider(Qt.Orientation.Horizontal)
        self.quality_slider.setRange(60, 100)
        self.quality_slider.setValue(95)
        self.quality_slider.setAccessibleName("JPEG 质量")
        self.quality_slider.setAccessibleDescription("可选范围 60 到 100")
        self.quality_value_label = QLabel("95")
        self.quality_value_label.setObjectName("numericValue")
        self.quality_value_label.setMinimumWidth(28)
        self.quality_value_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        quality_layout.addWidget(self.quality_slider, 1)
        quality_layout.addWidget(self.quality_value_label)
        form.addRow("JPEG 质量", quality_container)

        self.dpi_combo = QComboBox()
        self.dpi_combo.setAccessibleName("导出 DPI")
        for dpi in SUPPORTED_DPI:
            self.dpi_combo.addItem(str(dpi), dpi)
        self.dpi_combo.setCurrentIndex(self.dpi_combo.findData(300))
        form.addRow("DPI", self.dpi_combo)

        self.cut_lines_check = QCheckBox("包含裁剪线")
        self.cut_lines_check.setAccessibleName("高级导出包含裁剪线")
        self.cut_lines_check.setChecked(cut_lines_checked)
        form.addRow("裁剪线", self.cut_lines_check)

        self.estimate_value_label = QLabel("正在估算…")
        self.estimate_value_label.setObjectName("estimateValue")
        self.estimate_value_label.setAccessibleName("预估文件大小")
        form.addRow("预估文件大小", self.estimate_value_label)
        root.addLayout(form)

        self.dpi_note = QLabel(
            "管线原生为 300 DPI。150/200 DPI 会真实降采样以减小文件；"
            "600 DPI 只是放大，不会增加图像细节。"
        )
        self.dpi_note.setObjectName("dialogNote")
        self.dpi_note.setWordWrap(True)
        root.addWidget(self.dpi_note)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.Save
        )
        self.button_box.button(QDialogButtonBox.StandardButton.Cancel).setText(
            "取消"
        )
        self.button_box.button(QDialogButtonBox.StandardButton.Save).setText(
            "导出"
        )
        save_button = self.button_box.button(QDialogButtonBox.StandardButton.Save)
        save_button.setProperty("variant", "primary")
        save_button.style().unpolish(save_button)
        save_button.style().polish(save_button)
        self.button_box.rejected.connect(self.reject)
        self.button_box.accepted.connect(self.accept)
        root.addWidget(self.button_box)

        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.setInterval(ESTIMATE_DEBOUNCE_MS)
        self._estimate_timer.timeout.connect(self._update_estimate)

        self.object_combo.currentIndexChanged.connect(self._parameters_changed)
        self.format_combo.currentTextChanged.connect(self._parameters_changed)
        self.quality_slider.valueChanged.connect(self._parameters_changed)
        self.dpi_combo.currentIndexChanged.connect(self._parameters_changed)
        self.cut_lines_check.toggled.connect(self._parameters_changed)
        self._sync_control_states()
        self._estimate_timer.start()

    def options(self) -> AdvancedExportOptions:
        return AdvancedExportOptions(
            object_kind=str(self.object_combo.currentData()),
            format=self.format_combo.currentText(),
            quality=self.quality_slider.value(),
            dpi=int(self.dpi_combo.currentData()),
            draw_cut_lines=self.cut_lines_check.isChecked(),
        )

    def selected_image_and_size(
        self,
    ) -> tuple[Image.Image, tuple[float, float]]:
        options = self.options()
        if options.object_kind == PHOTO_OBJECT:
            if self._photo_image is None or self._photo_size_mm is None:
                raise RuntimeError("single-photo export is unavailable")
            return self._photo_image, self._photo_size_mm
        try:
            image = self._sheet_images[options.draw_cut_lines]
        except KeyError as error:
            raise RuntimeError("sheet export is unavailable") from error
        if self._sheet_size_mm is None:
            raise RuntimeError("sheet export size is unavailable")
        return image, self._sheet_size_mm

    def _parameters_changed(self, *_) -> None:
        self._sync_control_states()
        self.estimate_value_label.setText("正在估算…")
        self._estimate_timer.start()

    def _sync_control_states(self) -> None:
        options = self.options()
        self.quality_slider.setEnabled(options.format == "JPG")
        self.quality_value_label.setEnabled(options.format == "JPG")
        self.cut_lines_check.setEnabled(options.object_kind == SHEET_OBJECT)
        self.quality_value_label.setText(str(options.quality))

    def _update_estimate(self) -> None:
        try:
            image, (width_mm, height_mm) = self.selected_image_and_size()
            options = self.options()
            prepared = resample_to_dpi(
                image,
                width_mm,
                height_mm,
                options.dpi,
            )
            export_options = {"dpi": options.dpi}
            if options.format == "JPG":
                export_options["quality"] = options.quality
            byte_count = estimate_export_bytes(
                prepared,
                options.format,
                **export_options,
            )
        except (MemoryError, OSError, RuntimeError, ValueError):
            self.estimate_value_label.setText("无法预估")
            return
        self.estimate_value_label.setText(_format_byte_count(byte_count))


def _format_byte_count(byte_count: int) -> str:
    if byte_count < 1024:
        return f"{byte_count} B"
    if byte_count < 1024 * 1024:
        return f"{byte_count / 1024:.1f} KB"
    return f"{byte_count / (1024 * 1024):.1f} MB"
