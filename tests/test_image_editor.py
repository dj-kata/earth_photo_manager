from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainterPath
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from src.image_editor_window import (
    ImageEditorWindow,
    SelectionCanvas,
    TOOL_CROP,
    TOOL_FREEHAND,
)


_application = QApplication.instance() or QApplication([])


class ImageEditorTest(unittest.TestCase):
    def _source_image(self, directory: Path, name: str = "source.jpg") -> Path:
        image = QImage(120, 80, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        path = directory / name
        self.assertTrue(image.save(str(path), "JPEG"))
        return path

    def test_crop_aspect_constrains_drag(self) -> None:
        canvas = SelectionCanvas()
        canvas.set_image(QImage(400, 300, QImage.Format.Format_RGB32))
        canvas.set_tool(TOOL_CROP)
        canvas.set_crop_aspect(16.0 / 9.0)

        end = canvas._constrained_end(QPointF(20, 30), QPointF(220, 100))

        self.assertAlmostEqual((end.x() - 20) / (end.y() - 30), 16.0 / 9.0)

        edge = canvas._constrained_end(QPointF(380, 280), QPointF(400, 200))
        self.assertAlmostEqual(abs((edge.x() - 380) / (edge.y() - 280)), 16.0 / 9.0)
        self.assertLessEqual(edge.x(), 400)

    def test_freehand_selection_closes_the_drawn_loop(self) -> None:
        canvas = SelectionCanvas()
        canvas.set_image(QImage(200, 120, QImage.Format.Format_RGB32))
        canvas.set_tool(TOOL_FREEHAND)
        canvas._start = QPointF(10, 10)
        canvas._points = [QPointF(10, 10), QPointF(100, 10), QPointF(50, 80)]

        canvas._update_selection(QPointF(50, 80))

        self.assertTrue(canvas.selection_path().contains(QPointF(50, 30)))

    def test_effect_changes_only_selected_area_and_supports_undo(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            source = self._source_image(directory)
            window = ImageEditorWindow(source, {}, lambda image, _path: QImage(image))
            self.addCleanup(window.close)
            window.tool_combo.setCurrentIndex(1)
            path = QPainterPath()
            path.addRect(QRectF(20, 20, 40, 40))
            window.canvas._selection = path
            before = window._image.pixelColor(5, 5)

            window._apply_mosaic()

            self.assertEqual(window._image.pixelColor(5, 5), before)
            self.assertTrue(window.undo_button.isEnabled())
            window._undo()
            self.assertEqual(window._image, window._original)

    def test_gaussian_blur_softens_a_hard_edge(self) -> None:
        image = QImage(40, 20, QImage.Format.Format_RGB32)
        image.fill(QColor("#000000"))
        for y in range(image.height()):
            for x in range(20, image.width()):
                image.setPixelColor(x, y, QColor("#ffffff"))

        blurred = ImageEditorWindow._gaussian_blur(image, 8)

        edge = blurred.pixelColor(19, 10).red()
        self.assertGreater(edge, 0)
        self.assertLess(edge, 255)

    def test_output_fits_on_first_show_and_after_layout_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = self._source_image(Path(directory))
            window = ImageEditorWindow(source, {}, lambda image, _path: image)
            self.addCleanup(window.close)
            preview = window.output_preview
            for show in (window.show, window.showMaximized, window.showNormal):
                show()
                QApplication.processEvents()
                expected = window._output_image.size().scaled(
                    preview.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio
                )
                self.assertEqual(preview.pixmap().size(), expected)

    def test_output_preview_copy_and_save_use_output_renderer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            source = self._source_image(directory)
            output = directory / "edited.png"

            def render(image: QImage, _path: Path) -> QImage:
                result = image.scaled(60, 40)
                result.setPixelColor(0, 0, QColor("#ff0000"))
                return result

            window = ImageEditorWindow(source, {}, render)
            self.addCleanup(window.close)
            copied = []
            saved = []
            window.copied.connect(lambda: copied.append(True))
            window.saved.connect(saved.append)

            with patch.object(QApplication, "clipboard") as clipboard:
                window._copy()
                copied_pixmap = clipboard.return_value.setPixmap.call_args.args[0]
                self.assertEqual(copied_pixmap.size().width(), 60)
            with patch.object(QFileDialog, "getSaveFileName", return_value=(str(output), "")):
                window._save_as()

            self.assertEqual(copied, [True])
            self.assertEqual(saved, [output])
            self.assertEqual(QImage(str(output)).size().width(), 60)

    def test_save_rejects_overwriting_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = self._source_image(Path(temporary_directory))
            window = ImageEditorWindow(source, {}, lambda image, _path: QImage(image))
            self.addCleanup(window.close)
            with (
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(source), "")),
                patch.object(QMessageBox, "warning") as warning,
            ):
                window._save_as()
            warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
