"""Advanced export options and debounced in-memory size estimation."""

from __future__ import annotations

from dataclasses import dataclass

from PIL import Image
from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from core.export import (
    estimate_export_bytes,
    fit_quality_to_size,
    resample_to_dpi,
)


SUPPORTED_DPI = (150, 200, 300, 600)
ESTIMATE_DEBOUNCE_MS = 250
DEFAULT_SIZE_LIMIT_KB = 50
SIZE_LIMIT_RANGE_KB = (5, 10_000)
# Upload pages state limits in KB without saying whether they mean 1000 or
# 1024 bytes.  1000 is the stricter reading, so a file within it passes both.
BYTES_PER_LIMIT_KB = 1000


@dataclass(frozen=True)
class AdvancedExportOptions:
    format: str
    quality: int
    dpi: int
    max_kilobytes: int | None = None


class AdvancedExportDialog(QDialog):
    """Collect advanced export parameters for available 300 DPI images."""

    def __init__(
        self,
        *,
        photo_image: Image.Image,
        photo_size_mm: tuple[float, float],
        fixed_pixel_size: tuple[int, int] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._photo_image = photo_image
        self._photo_size_mm = photo_size_mm
        self._fitted_quality: int | None = None

        self.setWindowTitle("高级导出")
        self.setModal(True)
        self.setMinimumWidth(430)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(14)

        header_box = QVBoxLayout()
        header_box.setContentsMargins(0, 0, 0, 0)
        header_box.setSpacing(2)
        title = QLabel("高级导出")
        title.setObjectName("dialogTitle")
        subtitle = QLabel("调整单张电子照的格式、压缩质量与导出分辨率")
        subtitle.setObjectName("dialogSubtitle")
        header_box.addWidget(title)
        header_box.addWidget(subtitle)
        root.addLayout(header_box)

        top_divider = QFrame()
        top_divider.setObjectName("panelDivider")
        root.addWidget(top_divider)

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow
        )

        self.format_combo = QComboBox()
        self.format_combo.setAccessibleName("导出格式")
        self.format_combo.addItems(("JPG", "PNG", "PDF"))
        self.format_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        form.addRow("格式", self.format_combo)

        self.quality_stack = QStackedWidget()
        quality_container = QWidget()
        quality_rows = QVBoxLayout(quality_container)
        quality_rows.setContentsMargins(0, 0, 0, 0)
        quality_rows.setSpacing(8)
        quality_layout = QHBoxLayout()
        quality_layout.setContentsMargins(0, 0, 0, 0)
        quality_layout.setSpacing(10)
        self.quality_slider = QSlider(Qt.Orientation.Horizontal)
        self.quality_slider.setRange(60, 100)
        self.quality_slider.setValue(95)
        self.quality_slider.setAccessibleName("图像质量")
        self.quality_slider.setAccessibleDescription("可选范围 60 到 100")
        self.quality_value_label = QLabel("95")
        self.quality_value_label.setObjectName("numericValue")
        self.quality_value_label.setMinimumWidth(28)
        self.quality_value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        quality_layout.addWidget(self.quality_slider, 1)
        quality_layout.addWidget(self.quality_value_label)
        quality_rows.addLayout(quality_layout)

        size_limit_layout = QHBoxLayout()
        size_limit_layout.setContentsMargins(0, 0, 0, 0)
        size_limit_layout.setSpacing(8)
        self.size_limit_check = QCheckBox("限制大小 ≤")
        self.size_limit_check.setAccessibleName("限制文件大小")
        self.size_limit_spin = QDoubleSpinBox()
        self.size_limit_spin.setAccessibleName("文件大小上限")
        self.size_limit_spin.setDecimals(0)
        self.size_limit_spin.setRange(*SIZE_LIMIT_RANGE_KB)
        self.size_limit_spin.setValue(DEFAULT_SIZE_LIMIT_KB)
        size_limit_layout.addWidget(self.size_limit_check)
        size_limit_layout.addWidget(self.size_limit_spin, 1)
        size_limit_layout.addWidget(QLabel("KB"))
        quality_rows.addLayout(size_limit_layout)
        self.quality_stack.addWidget(quality_container)

        self.png_quality_note = QLabel("PNG 为无损格式，无需质量参数")
        self.png_quality_note.setObjectName("dialogNote")
        self.png_quality_note.setAccessibleName("PNG 质量说明")
        self.quality_stack.addWidget(self.png_quality_note)

        self.quality_label = QLabel("图像质量")
        form.addRow(self.quality_label, self.quality_stack)

        self.dpi_combo = QComboBox()
        self.dpi_combo.setAccessibleName("导出 DPI")
        for dpi in SUPPORTED_DPI:
            self.dpi_combo.addItem(str(dpi), dpi)
        self.dpi_combo.setCurrentIndex(self.dpi_combo.findData(300))
        self.dpi_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        form.addRow("DPI", self.dpi_combo)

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
        if fixed_pixel_size is not None:
            # Any DPI other than the native 300 would resample the photo away
            # from the exact pixels the user entered.
            self.dpi_combo.setEnabled(False)
            width_px, height_px = fixed_pixel_size
            self.dpi_note.setText(
                f"自定义像素规格固定导出 {width_px}×{height_px} px，"
                "DPI 不可调整。"
            )
        root.addWidget(self.dpi_note)

        bottom_divider = QFrame()
        bottom_divider.setObjectName("panelDivider")
        root.addWidget(bottom_divider)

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
        self.save_button = self.button_box.button(
            QDialogButtonBox.StandardButton.Save
        )
        self.save_button.setProperty("variant", "primary")
        self.save_button.style().unpolish(self.save_button)
        self.save_button.style().polish(self.save_button)
        self.button_box.rejected.connect(self.reject)
        self.button_box.accepted.connect(self.accept)
        root.addWidget(self.button_box)

        self._estimate_timer = QTimer(self)
        self._estimate_timer.setSingleShot(True)
        self._estimate_timer.setInterval(ESTIMATE_DEBOUNCE_MS)
        self._estimate_timer.timeout.connect(self._update_estimate)

        self.format_combo.currentTextChanged.connect(self._parameters_changed)
        self.quality_slider.valueChanged.connect(self._parameters_changed)
        self.dpi_combo.currentIndexChanged.connect(self._parameters_changed)
        self.size_limit_check.toggled.connect(self._parameters_changed)
        self.size_limit_spin.valueChanged.connect(self._parameters_changed)
        self._sync_control_states()
        self._estimate_timer.start()

    def options(self) -> AdvancedExportOptions:
        """Return the chosen options; a size limit replaces the slider's quality."""
        limited = self._size_limit_active()
        quality = self.quality_slider.value()
        if limited and self._fitted_quality is not None:
            quality = self._fitted_quality
        return AdvancedExportOptions(
            format=self.format_combo.currentText(),
            quality=quality,
            dpi=int(self.dpi_combo.currentData()),
            max_kilobytes=(
                int(self.size_limit_spin.value()) if limited else None
            ),
        )

    def accept(self) -> None:
        # Export can be pressed inside the debounce window, and the quality
        # handed out must have been fitted to the parameters now on screen.
        if self._estimate_timer.isActive():
            self._estimate_timer.stop()
            self._update_estimate()
        if self._size_limit_active() and self._fitted_quality is None:
            return
        super().accept()

    def selected_image_and_size(
        self,
    ) -> tuple[Image.Image, tuple[float, float]]:
        return self._photo_image, self._photo_size_mm

    def _size_limit_active(self) -> bool:
        """PNG is lossless, so only JPG and PDF have a quality to trade."""
        return (
            self.size_limit_check.isChecked()
            and self.format_combo.currentText() != "PNG"
        )

    def _parameters_changed(self, *_) -> None:
        self._fitted_quality = None
        self._sync_control_states()
        self.estimate_value_label.setText("正在估算…")
        self._estimate_timer.start()

    def _sync_control_states(self) -> None:
        options = self.options()
        self.quality_stack.setCurrentIndex(1 if options.format == "PNG" else 0)
        limited = self._size_limit_active()
        self.quality_slider.setEnabled(not limited)
        self.size_limit_spin.setEnabled(self.size_limit_check.isChecked())
        self.quality_value_label.setText(
            "自动" if limited else str(options.quality)
        )
        self.save_button.setEnabled(True)

    def _update_estimate(self) -> None:
        self._fitted_quality = None
        try:
            image, (width_mm, height_mm) = self.selected_image_and_size()
            options = self.options()
            prepared = resample_to_dpi(
                image,
                width_mm,
                height_mm,
                options.dpi,
            )
            if options.max_kilobytes is not None:
                fitted = fit_quality_to_size(
                    prepared,
                    options.format,
                    options.max_kilobytes * BYTES_PER_LIMIT_KB,
                    dpi=options.dpi,
                )
                if fitted is None:
                    self.quality_value_label.setText("—")
                    self.estimate_value_label.setText("最低质量也超出上限")
                    self.save_button.setEnabled(False)
                    return
                self._fitted_quality, byte_count = fitted
                self.quality_value_label.setText(str(self._fitted_quality))
            else:
                export_options = {"dpi": options.dpi}
                if options.format != "PNG":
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
