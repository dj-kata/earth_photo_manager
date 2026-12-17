from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, Signal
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
)
from PySide6.QtWidgets import (
    QApplication,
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


TOOL_CROP = "crop"
TOOL_RECTANGLE = "rectangle"
TOOL_ELLIPSE = "ellipse"
TOOL_FREEHAND = "freehand"


class SelectionCanvas(QWidget):
    selection_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumSize(560, 420)
        self.setMouseTracking(True)
        self.setStyleSheet("background: #202124;")
        self._image = QImage()
        self._tool = TOOL_RECTANGLE
        self._crop_aspect: float | None = None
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

    def set_crop_aspect(self, aspect: float | None) -> None:
        self._crop_aspect = aspect
        if self._tool == TOOL_CROP:
            self.clear_selection()

    def selection_path(self) -> QPainterPath:
        return QPainterPath(self._selection)

    def clear_selection(self) -> None:
        self._start = None
        self._points = []
        self._selection = QPainterPath()
        self.selection_changed.emit(False)
        self.update()

    def _image_rect(self) -> QRectF:
        if self._image.isNull() or self.width() <= 0 or self.height() <= 0:
            return QRectF()
        size = QSize(self._image.size())
        size.scale(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF(
            (self.width() - size.width()) / 2.0,
            (self.height() - size.height()) / 2.0,
            size.width(),
            size.height(),
        )

    def _to_image_point(self, position: QPointF) -> QPointF | None:
        target = self._image_rect()
        if target.isEmpty() or not target.contains(position):
            return None
        x = (position.x() - target.left()) * self._image.width() / target.width()
        y = (position.y() - target.top()) * self._image.height() / target.height()
        return QPointF(
            min(max(x, 0.0), float(self._image.width())),
            min(max(y, 0.0), float(self._image.height())),
        )

    def _constrained_end(self, start: QPointF, end: QPointF) -> QPointF:
        aspect = self._crop_aspect if self._tool == TOOL_CROP else None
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
        self.selection_changed.emit(
            not path.isEmpty()
            and path.boundingRect().width() >= 2.0
            and path.boundingRect().height() >= 2.0
        )
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        point = self._to_image_point(event.position())
        if point is None:
            return
        self._start = point
        self._points = [point]
        self._selection = QPainterPath()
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
        if self._selection.isEmpty():
            return
        painter.save()
        painter.translate(target.left(), target.top())
        painter.scale(
            target.width() / self._image.width(),
            target.height() / self._image.height(),
        )
        painter.fillPath(self._selection, QColor(0, 120, 215, 55))
        scale = max(target.width() / self._image.width(), 0.001)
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
        self._undo_stack: list[QImage] = []

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setWindowTitle(self._tr("window_title", name=source_path.name))
        self.resize(1180, 760)

        self.canvas = SelectionCanvas()
        self.tool_combo = QComboBox()
        for key, tool in (
            ("tool_crop", TOOL_CROP),
            ("tool_rectangle", TOOL_RECTANGLE),
            ("tool_ellipse", TOOL_ELLIPSE),
            ("tool_freehand", TOOL_FREEHAND),
        ):
            self.tool_combo.addItem(self._tr(key), tool)
        self.aspect_combo = QComboBox()
        for label, value in (
            (self._tr("aspect_free"), None),
            ("1:1", 1.0),
            ("3:2", 3.0 / 2.0),
            ("4:3", 4.0 / 3.0),
            ("16:9", 16.0 / 9.0),
        ):
            self.aspect_combo.addItem(label, value)

        self.blur_slider = QSlider(Qt.Orientation.Horizontal)
        self.blur_slider.setRange(1, 30)
        self.blur_slider.setValue(10)
        self.blur_value = QLabel("10")
        self.mosaic_slider = QSlider(Qt.Orientation.Horizontal)
        self.mosaic_slider.setRange(2, 100)
        self.mosaic_slider.setValue(16)
        self.mosaic_value = QLabel("16")

        self.crop_button = QPushButton(self._tr("apply_crop"))
        self.blur_button = QPushButton(self._tr("apply_blur"))
        self.mosaic_button = QPushButton(self._tr("apply_mosaic"))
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
        selection_form.addRow("", self.crop_button)
        selection_form.addRow("", self.clear_button)
        controls_layout.addWidget(selection_group)

        effect_group = QGroupBox(self._tr("effects"))
        effect_layout = QFormLayout(effect_group)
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
        self.canvas.selection_changed.connect(self._update_controls)
        self.blur_slider.valueChanged.connect(
            lambda value: self.blur_value.setText(str(value))
        )
        self.mosaic_slider.valueChanged.connect(
            lambda value: self.mosaic_value.setText(str(value))
        )
        self.crop_button.clicked.connect(self._apply_crop)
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
        self.aspect_combo.setEnabled(tool == TOOL_CROP)
        self._update_controls(False)

    def _aspect_changed(self) -> None:
        value = self.aspect_combo.currentData()
        self.canvas.set_crop_aspect(float(value) if value is not None else None)

    def _update_controls(self, has_selection: bool) -> None:
        tool = str(self.tool_combo.currentData())
        self.crop_button.setEnabled(has_selection and tool == TOOL_CROP)
        self.blur_button.setEnabled(has_selection and tool != TOOL_CROP)
        self.mosaic_button.setEnabled(has_selection and tool != TOOL_CROP)
        self.clear_button.setEnabled(has_selection)
        self.undo_button.setEnabled(bool(self._undo_stack))
        self.reset_button.setEnabled(self._image != self._original)

    def _remember_image(self) -> None:
        self._undo_stack.append(QImage(self._image))
        del self._undo_stack[:-10]

    def _set_edited_image(self, image: QImage) -> None:
        self._image = QImage(image)
        self.canvas.set_image(self._image)
        self._refresh_output()
        self._update_controls(False)

    def _selection_bounds(self) -> QRect:
        return self.canvas.selection_path().boundingRect().toAlignedRect().intersected(
            self._image.rect()
        )

    def _apply_crop(self) -> None:
        bounds = self._selection_bounds()
        if bounds.width() < 2 or bounds.height() < 2:
            return
        self._remember_image()
        self._set_edited_image(self._image.copy(bounds))
        self.status.setText(self._tr("crop_applied"))

    def _apply_blur(self) -> None:
        self._apply_effect(self._gaussian_blur, self.blur_slider.value())
        self.status.setText(self._tr("blur_applied"))

    def _apply_mosaic(self) -> None:
        self._apply_effect(self._mosaic, self.mosaic_slider.value())
        self.status.setText(self._tr("mosaic_applied"))

    def _apply_effect(
        self, effect: Callable[[QImage, int], QImage], amount: int
    ) -> None:
        path = self.canvas.selection_path()
        bounds = self._selection_bounds()
        if path.isEmpty() or bounds.width() < 2 or bounds.height() < 2:
            return
        self._remember_image()
        source = self._image.copy(bounds)
        processed = effect(source, amount)
        result = QImage(self._image)
        painter = QPainter(result)
        painter.setClipPath(path)
        painter.drawImage(bounds.topLeft(), processed)
        painter.end()
        self._set_edited_image(result)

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
        self._set_edited_image(self._undo_stack.pop())
        self.status.setText(self._tr("undone"))

    def _reset(self) -> None:
        if self._image == self._original:
            return
        self._remember_image()
        self._set_edited_image(QImage(self._original))
        self.status.setText(self._tr("reset_done"))

    def _refresh_output(self) -> None:
        self._output_image = self._output_renderer(self._image, self.source_path)
        self._fit_output_preview()

    def refresh_output(self) -> None:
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
        self.closed.emit()
        super().closeEvent(event)
