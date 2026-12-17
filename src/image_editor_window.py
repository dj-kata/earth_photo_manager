from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QImage,
    QImageReader,
    QImageWriter,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)


from src.settings import AppSettings, ImageEditorSettings


CANVAS_MARGIN = 50
TOOL_RECTANGLE = "rectangle"
TOOL_ELLIPSE = "ellipse"
TOOL_FREEHAND = "freehand"


@dataclass
class EditSnapshot:
    image: QImage
    crop: QRect
    crop_enabled: bool
    selection: QPainterPath
    tool_index: int
    aspect_index: int


class SelectionCanvas(QWidget):
    selection_starting = Signal()
    selection_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(560, 420)
        self.setMouseTracking(True)
        self.setStyleSheet("background: #202124;")
        self._image = QImage()
        self._tool = TOOL_RECTANGLE
        self._selection_aspect: float | None = None
        self.output_crop = QRect()
        self.previewing = False
        self._selection = QPainterPath()
        self._start: QPointF | None = None
        self._points: list[QPointF] = []

    def set_image(self, image: QImage, *, clear_selection: bool = True) -> None:
        self._image = QImage(image)
        if clear_selection:
            self.clear_selection()
        self.update()

    def set_tool(self, tool: str) -> None:
        self._tool = tool
        self.clear_selection()

    def set_selection_aspect(self, aspect: float | None) -> None:
        self._selection_aspect = aspect
        if self._tool != TOOL_FREEHAND:
            self.clear_selection()

    def selection_path(self) -> QPainterPath:
        # Clip the completed shape, not the points defining an ellipse or loop.
        image_rect = QRectF(self._image.rect())
        if image_rect.contains(self._selection.boundingRect()):
            return QPainterPath(self._selection)
        boundary = QPainterPath()
        boundary.addRect(image_rect)
        return self._selection.intersected(boundary)

    def clear_selection(self) -> None:
        self.restore_selection(QPainterPath())

    def selection_outline(self) -> QPainterPath:
        bounds = self.selection_path().boundingRect()
        if bounds.width() < 2 or bounds.height() < 2:
            return QPainterPath()
        return QPainterPath(self._selection)

    def restore_selection(self, path: QPainterPath) -> None:
        self._start = None
        self._points = []
        self._selection = QPainterPath(path)
        self.selection_changed.emit(not path.isEmpty())
        self.update()

    def _image_rect(self) -> QRectF:
        if self._image.isNull() or self.width() <= 0 or self.height() <= 0:
            return QRectF()
        size = QSize(self._image.size())
        # Leave room to start a drag beyond any of the four edges.
        available = self.size() - QSize(2 * CANVAS_MARGIN, 2 * CANVAS_MARGIN)
        size.scale(available, Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF(
            (self.width() - size.width()) / 2.0,
            (self.height() - size.height()) / 2.0,
            size.width(),
            size.height(),
        )

    def _to_image_point(self, position: QPointF) -> QPointF | None:
        target = self._image_rect()
        if target.isEmpty():
            return None
        x = (position.x() - target.left()) * self._image.width() / target.width()
        y = (position.y() - target.top()) * self._image.height() / target.height()
        return QPointF(x, y)

    def _constrained_end(self, start: QPointF, end: QPointF) -> QPointF:
        aspect = self._selection_aspect
        if aspect is None:
            return end
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        if abs(dx) < 1.0 and abs(dy) < 1.0:
            return end
        if abs(dx) / max(abs(dy), 0.001) > aspect:
            dy = math.copysign(abs(dx) / aspect, dy or 1.0)
        else:
            dx = math.copysign(abs(dy) * aspect, dx or 1.0)
        image_rect = QRectF(self._image.rect())
        if not image_rect.contains(start) or not image_rect.contains(end):
            return QPointF(start.x() + dx, start.y() + dy)
        scale = 1.0
        if dx < 0:
            scale = min(scale, start.x() / -dx)
        elif dx > 0:
            scale = min(scale, (self._image.width() - start.x()) / dx)
        if dy < 0:
            scale = min(scale, start.y() / -dy)
        elif dy > 0:
            scale = min(scale, (self._image.height() - start.y()) / dy)
        return QPointF(start.x() + dx * scale, start.y() + dy * scale)

    def _update_selection(self, end: QPointF) -> None:
        if self._start is None:
            return
        path = QPainterPath()
        if self._tool == TOOL_FREEHAND:
            if not self._points:
                return
            path.moveTo(self._points[0])
            for point in self._points[1:]:
                path.lineTo(point)
            if len(self._points) > 2:
                path.closeSubpath()
        else:
            end = self._constrained_end(self._start, end)
            rect = QRectF(self._start, end).normalized()
            if self._tool == TOOL_ELLIPSE:
                path.addEllipse(rect)
            else:
                path.addRect(rect)
        self._selection = path
        bounds = self.selection_path().boundingRect()
        self.selection_changed.emit(
            (self._tool != TOOL_FREEHAND or len(self._points) >= 3)
            and bounds.width() >= 2.0
            and bounds.height() >= 2.0
        )
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = self._to_image_point(event.position())
        if point is None:
            return
        self.selection_starting.emit()
        self.clear_selection()
        self._start = point
        self._points = [point]
        event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._start is None:
            super().mouseMoveEvent(event)
            return
        point = self._to_image_point(event.position())
        if point is None:
            return
        if self._tool == TOOL_FREEHAND:
            self._points.append(point)
        self._update_selection(point)
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._start is None:
            super().mouseReleaseEvent(event)
            return
        point = self._to_image_point(event.position())
        if point is not None:
            if self._tool == TOOL_FREEHAND:
                self._points.append(point)
            self._update_selection(point)
        self._start = None
        event.accept()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#202124"))
        if self._image.isNull():
            return
        target = self._image_rect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(target, self._image)
        if self._selection.isEmpty() and self.output_crop.isEmpty():
            return
        painter.save()
        painter.translate(target.left(), target.top())
        painter.scale(
            target.width() / self._image.width(),
            target.height() / self._image.height(),
        )
        scale = max(target.width() / self._image.width(), 0.001)
        if not self.output_crop.isEmpty():
            shade = QPainterPath()
            shade.addRect(QRectF(self._image.rect()))
            shade.addRect(QRectF(self.output_crop))
            painter.fillPath(shade, QColor(0, 0, 0, 115))
            painter.setPen(QPen(QColor("#ffcf57"), 1.5 / scale))
            painter.drawRect(QRectF(self.output_crop))
        if not self.previewing:
            painter.fillPath(self.selection_path(), QColor(0, 120, 215, 55))
        painter.setPen(QPen(QColor("#ffffff"), 2.0 / scale, Qt.PenStyle.DashLine))
        painter.drawPath(self._selection)
        painter.restore()


class ImageEditorWindow(QMainWindow):
    closed = Signal()
    copied = Signal()
    saved = Signal(Path)

    def __init__(
        self,
        source_path: Path,
        texts: dict[str, str],
        output_renderer: Callable[[QImage, Path], QImage],
        settings: AppSettings | None = None,
    ) -> None:
        super().__init__()
        self.source_path = source_path
        self._texts = texts
        self._output_renderer = output_renderer
        self._original = self._read_image(source_path)
        if self._original.isNull():
            raise ValueError(self._tr("load_failed", error=source_path))
        self._image = QImage(self._original)
        self._output_image = QImage()
        self._preview_slider: QSlider | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(40)
        self._preview_timer.timeout.connect(self._render_preview)
        self._crop = QRect()
        self._undo_stack: list[EditSnapshot] = []

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(self._tr("window_title", name=source_path.name))
        self.resize(1180, 760)

        self.canvas = SelectionCanvas()
        initial = settings.image_editor_settings() if settings else ImageEditorSettings()
        self.tool_combo = QComboBox()
        for key, tool in (
            ("tool_rectangle", TOOL_RECTANGLE),
            ("tool_ellipse", TOOL_ELLIPSE),
            ("tool_freehand", TOOL_FREEHAND),
        ):
            self.tool_combo.addItem(self._tr(key), tool)
        self.tool_combo.setCurrentIndex(max(0, self.tool_combo.findData(initial.shape)))
        self.aspect_combo = QComboBox()
        for label, value in (
            (self._tr("aspect_free"), None),
            ("1:1", 1.0),
            ("3:2", 3.0 / 2.0),
            ("4:3", 4.0 / 3.0),
            ("3:4", 3.0 / 4.0),
            ("16:9", 16.0 / 9.0),
            ("9:16", 9.0 / 16.0),
        ):
            self.aspect_combo.addItem(label, value)

        self.blur_slider = QSlider(Qt.Orientation.Horizontal)
        self.blur_slider.setRange(1, 300)
        self.blur_slider.setValue(initial.blur)
        self.blur_value = QLabel(str(self.blur_slider.value()))
        self.mosaic_slider = QSlider(Qt.Orientation.Horizontal)
        self.mosaic_slider.setRange(2, 200)
        self.mosaic_slider.setValue(initial.mosaic)
        self.mosaic_value = QLabel(str(self.mosaic_slider.value()))

        if settings is not None:
            self.tool_combo.currentIndexChanged.connect(
                lambda index: settings.set_image_editor_shape(self.tool_combo.itemData(index))
            )
            self.blur_slider.valueChanged.connect(settings.set_image_editor_blur)
            self.mosaic_slider.valueChanged.connect(settings.set_image_editor_mosaic)

        self.crop_button = QPushButton(self._tr("apply_crop"))
        self.crop_enabled = QCheckBox(self._tr("crop_enabled"))
        self.blur_button = QPushButton(self._tr("apply_blur"))
        self.mosaic_button = QPushButton(self._tr("apply_mosaic"))
        self.cancel_preview_button = QPushButton(self._tr("cancel_preview"))
        self.cancel_shortcut = QShortcut("Esc", self)
        self.cancel_shortcut.activated.connect(self._cancel_preview)
        self.cancel_preview_button.setEnabled(False)
        self.clear_button = QPushButton(self._tr("clear_selection"))
        self.undo_button = QPushButton(self._tr("undo"))
        self.reset_button = QPushButton(self._tr("reset"))
        self.copy_button = QPushButton(self._tr("copy"))
        self.save_button = QPushButton(self._tr("save_as"))
        self.output_preview = QLabel()
        self.output_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.output_preview.setMinimumSize(300, 220)
        self.output_preview.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored
        )
        self.output_preview.installEventFilter(self)
        self.output_preview.setStyleSheet("background: #202124; color: #d7dce2;")
        self.output_preview.setToolTip(self._tr("output_help"))
        self.status = QLabel()
        self.status.setWordWrap(True)

        self._build_ui()
        self._connect_signals()
        self._tool_changed()
        self._aspect_changed()
        self.canvas.set_image(self._image)
        self._refresh_output()
        self._update_controls(False)

    def _build_ui(self) -> None:
        controls = QWidget()
        controls.setMaximumWidth(360)
        controls_layout = QVBoxLayout(controls)

        selection_group = QGroupBox(self._tr("selection"))
        selection_form = QFormLayout(selection_group)
        selection_form.addRow(self._tr("tool"), self.tool_combo)
        selection_form.addRow(self._tr("aspect"), self.aspect_combo)
        selection_form.addRow("", self.clear_button)
        controls_layout.addWidget(selection_group)

        effect_group = QGroupBox(self._tr("effects"))
        effect_layout = QFormLayout(effect_group)
        effect_layout.addRow(self.crop_button)
        effect_layout.addRow(self.crop_enabled)
        blur_row = QWidget()
        blur_layout = QHBoxLayout(blur_row)
        blur_layout.setContentsMargins(0, 0, 0, 0)
        blur_layout.addWidget(self.blur_slider, 1)
        blur_layout.addWidget(self.blur_value)
        effect_layout.addRow(self._tr("blur_strength"), blur_row)
        effect_layout.addRow("", self.blur_button)
        mosaic_row = QWidget()
        mosaic_layout = QHBoxLayout(mosaic_row)
        mosaic_layout.setContentsMargins(0, 0, 0, 0)
        mosaic_layout.addWidget(self.mosaic_slider, 1)
        mosaic_layout.addWidget(self.mosaic_value)
        effect_layout.addRow(self._tr("mosaic_size"), mosaic_row)
        effect_layout.addRow("", self.mosaic_button)
        effect_layout.addRow(self.cancel_preview_button)
        controls_layout.addWidget(effect_group)

        history_row = QHBoxLayout()
        history_row.addWidget(self.undo_button)
        history_row.addWidget(self.reset_button)
        controls_layout.addLayout(history_row)
        controls_layout.addWidget(QLabel(self._tr("output_preview")))
        controls_layout.addWidget(self.output_preview, 1)
        controls_layout.addWidget(QLabel(self._tr("output_help")))
        controls_layout.addWidget(self.status)
        output_row = QHBoxLayout()
        output_row.addWidget(self.copy_button)
        output_row.addWidget(self.save_button)
        controls_layout.addLayout(output_row)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.addWidget(self.canvas, 1)
        layout.addWidget(controls)
        self.setCentralWidget(central)

    def _connect_signals(self) -> None:
        self.tool_combo.currentIndexChanged.connect(self._tool_changed)
        self.aspect_combo.currentIndexChanged.connect(self._aspect_changed)
        self.canvas.selection_starting.connect(self._commit_preview)
        self.canvas.selection_changed.connect(self._selection_changed)
        for slider, label in (
            (self.blur_slider, self.blur_value),
            (self.mosaic_slider, self.mosaic_value),
        ):
            slider.valueChanged.connect(label.setNum)
            slider.valueChanged.connect(lambda _, s=slider: self._preview_effect(s))
            slider.sliderPressed.connect(lambda s=slider: self._preview_effect(s))
        self.cancel_preview_button.clicked.connect(self._cancel_preview)
        self.crop_button.clicked.connect(self._apply_crop)
        self.crop_enabled.clicked.connect(self._toggle_crop)
        self.blur_button.clicked.connect(self._apply_blur)
        self.mosaic_button.clicked.connect(self._apply_mosaic)
        self.clear_button.clicked.connect(self.canvas.clear_selection)
        self.undo_button.clicked.connect(self._undo)
        self.reset_button.clicked.connect(self._reset)
        self.copy_button.clicked.connect(self._copy)
        self.save_button.clicked.connect(self._save_as)

    @staticmethod
    def _read_image(path: Path) -> QImage:
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        return reader.read()

    def _tr(self, key: str, **values: object) -> str:
        text = self._texts.get(key, key)
        return text.format(**values) if values else text

    def _tool_changed(self) -> None:
        tool = str(self.tool_combo.currentData())
        self.canvas.set_tool(tool)
        self.aspect_combo.setEnabled(tool != TOOL_FREEHAND)
        self.crop_button.setText(
            self._tr("apply_crop" if tool == TOOL_RECTANGLE else "crop_bounds")
        )

    def _aspect_changed(self) -> None:
        value = self.aspect_combo.currentData()
        self.canvas.set_selection_aspect(float(value) if value is not None else None)

    def _selection_changed(self, has_selection: bool) -> None:
        if not has_selection and self._preview_slider is not None:
            self._cancel_preview()
        else:
            self._update_controls(has_selection)

    def _update_controls(self, has_selection: bool) -> None:
        previewing = self._preview_slider is not None
        self.cancel_shortcut.setEnabled(previewing)
        self.cancel_preview_button.setEnabled(previewing)
        self.copy_button.setEnabled(not previewing)
        self.save_button.setEnabled(not previewing)
        self.clear_button.setEnabled(has_selection)
        self.blur_slider.setEnabled(has_selection)
        self.mosaic_slider.setEnabled(has_selection)
        self.blur_button.setEnabled(
            has_selection and self._preview_slider is not self.mosaic_slider
        )
        self.mosaic_button.setEnabled(
            has_selection and self._preview_slider is not self.blur_slider
        )
        self.crop_button.setEnabled(has_selection and not previewing)
        self.crop_enabled.setEnabled(not self._crop.isEmpty() and not previewing)
        self.undo_button.setEnabled(bool(self._undo_stack) and not previewing)
        self.reset_button.setEnabled(
            not previewing and (
                not self._crop.isEmpty() or self._image.cacheKey() != self._original.cacheKey()
            )
        )

    def _preview_effect(self, slider: QSlider) -> None:
        if not slider.isEnabled():
            return
        self._preview_slider = slider
        self._update_controls(True)
        self.status.setText(self._tr("preview_pending"))
        # Coalesce rapid changes without waiting for the drag to end.
        if not self._preview_timer.isActive():
            self._preview_timer.start()

    def _render_preview(self) -> None:
        slider = self._preview_slider
        if slider is None:
            return
        effect = self._gaussian_blur if slider is self.blur_slider else self._mosaic
        result = self._effect_image(effect, slider.value(), preview=True)
        if result is None:
            self._cancel_preview()
            return
        self.canvas.previewing = True
        self.canvas.set_image(result, clear_selection=False)
        self._refresh_output(result)

    def _commit_preview(self) -> None:
        if self._preview_slider is self.blur_slider:
            self._apply_blur()
        elif self._preview_slider is self.mosaic_slider:
            self._apply_mosaic()

    def _stop_preview(self) -> None:
        self._preview_timer.stop()
        self._preview_slider = None
        self.canvas.previewing = False

    def _cancel_preview(self) -> None:
        self._stop_preview()
        self.canvas.set_image(self._image, clear_selection=False)
        self._refresh_output()
        self._update_controls(not self.canvas.selection_path().isEmpty())
        self.status.clear()

    def _remember_edit(self, *, crop_enabled: bool | None = None) -> None:
        if crop_enabled is None:
            crop_enabled = self.crop_enabled.isChecked()
        self._undo_stack.append(EditSnapshot(
            self._image, self._crop, crop_enabled,
            self.canvas.selection_outline(),
            self.tool_combo.currentIndex(), self.aspect_combo.currentIndex(),
        ))
        del self._undo_stack[:-10]
        self.undo_button.setEnabled(True)

    def _set_edited_image(self, image: QImage, *, keep_selection: bool = False) -> None:
        self._image = QImage(image)
        self.canvas.set_image(self._image, clear_selection=not keep_selection)
        self._refresh_output()
        self._update_controls(keep_selection)

    def _selection_bounds(self) -> QRect:
        return self.canvas.selection_path().boundingRect().toAlignedRect().intersected(
            self._image.rect()
        )

    def _apply_crop(self) -> None:
        bounds = self._selection_bounds()
        if bounds.width() < 2 or bounds.height() < 2:
            return
        if self.crop_enabled.isChecked() and self._crop == bounds:
            return
        self._remember_edit()
        self._crop = bounds
        self.crop_enabled.setChecked(True)
        self._update_controls(True)
        self._refresh_output()
        self.status.setText(self._tr("crop_applied"))

    def _toggle_crop(self, enabled: bool) -> None:
        # clicked is emitted after the checkbox has changed.
        self._remember_edit(crop_enabled=not enabled)
        self._refresh_output()
        self.status.clear()

    def _apply_blur(self) -> None:
        self._apply_effect(self._gaussian_blur, self.blur_slider.value())
        self.status.setText(self._tr("blur_applied"))

    def _apply_mosaic(self) -> None:
        self._apply_effect(self._mosaic, self.mosaic_slider.value())
        self.status.setText(self._tr("mosaic_applied"))

    def _apply_effect(
        self, effect: Callable[[QImage, int], QImage], amount: int
    ) -> None:
        self._stop_preview()
        result = self._effect_image(effect, amount)
        if result is not None:
            self._remember_edit()
            self._set_edited_image(result, keep_selection=True)

    def _effect_image(
        self, effect: Callable[[QImage, int], QImage], amount: int, *, preview: bool = False
    ) -> QImage | None:
        path = self.canvas.selection_path()
        bounds = self._selection_bounds()
        if path.isEmpty() or bounds.width() < 2 or bounds.height() < 2:
            return None
        source = self._image.copy(bounds)
        long_edge = max(bounds.width(), bounds.height())
        if preview and effect is self._gaussian_blur and long_edge > 900:
            # Limit the six blur passes while dragging. Apply uses the full selection.
            source = source.scaled(
                900, 900, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            amount = max(1, round(amount * 900 / long_edge))
        processed = effect(source, amount)
        result = QImage(self._image)
        painter = QPainter(result)
        painter.setClipPath(path)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(bounds, processed)
        painter.end()
        return result

    @staticmethod
    def _gaussian_blur(image: QImage, radius: int) -> QImage:
        rgba = image.convertToFormat(QImage.Format.Format_RGBA8888)
        width, height = rgba.width(), rgba.height()
        array = np.frombuffer(rgba.bits(), dtype=np.uint8).reshape(height, width, 4)
        # Three box passes closely approximate a Gaussian while keeping memory
        # bounded for full-resolution photographs.
        values = array[:, :, :3].copy()
        box_radius = max(1, round(radius / 2.5))
        for _pass in range(3):
            values = ImageEditorWindow._box_blur(values, box_radius, axis=1)
            values = ImageEditorWindow._box_blur(values, box_radius, axis=0)
        result = np.empty_like(array)
        result[:, :, :3] = values
        result[:, :, 3] = array[:, :, 3]
        return QImage(
            result.data,
            width,
            height,
            width * 4,
            QImage.Format.Format_RGBA8888,
        ).copy()

    @staticmethod
    def _box_blur(values: np.ndarray, radius: int, axis: int) -> np.ndarray:
        output = np.empty_like(values)
        window = radius * 2 + 1
        chunk_size = 128
        if axis == 1:
            length = values.shape[1]
            for start in range(0, values.shape[0], chunk_size):
                chunk = values[start : start + chunk_size]
                padded = np.pad(chunk, ((0, 0), (radius, radius), (0, 0)), mode="edge")
                prefix = np.cumsum(padded, axis=1, dtype=np.uint32)
                prefix = np.pad(prefix, ((0, 0), (1, 0), (0, 0)))
                sums = prefix[:, window : window + length] - prefix[:, :length]
                output[start : start + chunk_size] = sums // window
            return output

        length = values.shape[0]
        for start in range(0, values.shape[1], chunk_size):
            chunk = values[:, start : start + chunk_size]
            padded = np.pad(chunk, ((radius, radius), (0, 0), (0, 0)), mode="edge")
            prefix = np.cumsum(padded, axis=0, dtype=np.uint32)
            prefix = np.pad(prefix, ((1, 0), (0, 0), (0, 0)))
            sums = prefix[window : window + length] - prefix[:length]
            output[:, start : start + chunk_size] = sums // window
        return output

    @staticmethod
    def _mosaic(image: QImage, block_size: int) -> QImage:
        small = image.scaled(
            max(1, image.width() // block_size),
            max(1, image.height() // block_size),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        return small.scaled(
            image.size(),
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )

    def _undo(self) -> None:
        if not self._undo_stack:
            return
        state = self._undo_stack.pop()
        self._crop = state.crop
        self.crop_enabled.setChecked(state.crop_enabled)
        self._set_edited_image(state.image)
        if not state.selection.isEmpty():
            # Restoring history should not overwrite the last user-selected tool.
            with QSignalBlocker(self.tool_combo):
                self.tool_combo.setCurrentIndex(state.tool_index)
            self._tool_changed()
            self.aspect_combo.setCurrentIndex(state.aspect_index)
            self.canvas.restore_selection(state.selection)
        self.status.setText(self._tr("undone"))

    def _reset(self) -> None:
        self._remember_edit()
        self._crop = QRect()
        self.crop_enabled.setChecked(False)
        self._set_edited_image(QImage(self._original))
        self.status.setText(self._tr("reset_done"))

    def _refresh_output(self, image: QImage | None = None) -> None:
        crop = self._crop if self.crop_enabled.isChecked() else QRect()
        self.canvas.output_crop = crop
        self.canvas.update()
        if image is None:
            image = self._image
        if not crop.isEmpty():
            image = image.copy(crop)
        self._output_image = self._output_renderer(image, self.source_path)
        self._fit_output_preview()

    def refresh_output(self) -> None:
        if self._preview_slider is not None:
            self._render_preview()
        else:
            self._refresh_output()

    def _fit_output_preview(self) -> None:
        if self._output_image.isNull():
            self.output_preview.setPixmap(QPixmap())
            self.output_preview.setText(self._tr("preview_unavailable"))
            return
        preview = self._output_image.scaled(
            self.output_preview.contentsRect().size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.output_preview.setText("")
        self.output_preview.setPixmap(QPixmap.fromImage(preview))

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Resize and watched is self.output_preview:
            self._fit_output_preview()
        return super().eventFilter(watched, event)

    def _copy(self) -> None:
        if self._output_image.isNull():
            return
        QApplication.clipboard().setPixmap(QPixmap.fromImage(self._output_image))
        self.copied.emit()
        self.status.setText(self._tr("copied"))

    def _save_as(self) -> None:
        default = self.source_path.with_name(f"{self.source_path.stem}_edited.jpg")
        path_text, _selected_filter = QFileDialog.getSaveFileName(
            self,
            self._tr("save_title"),
            str(default),
            self._tr("image_filter"),
        )
        if not path_text:
            return
        path = Path(path_text)
        if not path.suffix:
            path = path.with_suffix(".jpg")
        if path.resolve() == self.source_path.resolve():
            QMessageBox.warning(
                self,
                self._tr("save_failed_title"),
                self._tr("save_separate_file"),
            )
            return
        writer = QImageWriter(str(path))
        if path.suffix.casefold() in {".jpg", ".jpeg"}:
            writer.setQuality(95)
        if not writer.write(self._output_image):
            QMessageBox.critical(
                self,
                self._tr("save_failed_title"),
                self._tr("save_failed", error=writer.errorString()),
            )
            return
        self.saved.emit(path)
        self.status.setText(self._tr("saved", path=path))

    def closeEvent(self, event) -> None:  # noqa: N802
        self._preview_timer.stop()
        self.closed.emit()
        super().closeEvent(event)
