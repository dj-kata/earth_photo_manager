from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainterPath
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from src import app_paths
from src.main_window import MainWindow
from src.models import ImageFile
from src.settings import AppSettings, CopyBehaviorSettings
from src.image_editor_window import (
    ImageEditorWindow,
    SelectionCanvas,
    TOOL_RECTANGLE,
    TOOL_ELLIPSE,
    TOOL_FREEHAND,
)


_application = QApplication.instance() or QApplication([])


class ImageEditorTest(unittest.TestCase):
    def _wait_for_preview(self, predicate):
        deadline = time.monotonic() + 2.0
        while not predicate():
            if time.monotonic() >= deadline:
                self.fail("Timed out waiting for the image preview")
            QTest.qWait(10)

    def _source_image(self, directory: Path, name: str = "source.jpg") -> Path:
        image = QImage(120, 80, QImage.Format.Format_RGB32)
        image.fill(QColor("#336699"))
        path = directory / name
        self.assertTrue(image.save(str(path), "JPEG"))
        return path

    def test_editor_restores_last_changed_values_across_windows(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=root))
        settings = AppSettings()
        first = ImageEditorWindow(
            self._source_image(root), {}, lambda image, _: image, settings
        )
        second = ImageEditorWindow(
            self._source_image(root, "second.jpg"), {}, lambda image, _: image, settings
        )
        first.tool_combo.setCurrentIndex(first.tool_combo.findData(TOOL_ELLIPSE))
        first.blur_slider.setValue(175)
        second.mosaic_slider.setValue(123)
        second.close()
        first.close()
        settings._settings.sync()
        restored = ImageEditorWindow(
            self._source_image(root, "third.jpg"), {}, lambda image, _: image, AppSettings()
        )
        self.addCleanup(restored.close)
        self.assertEqual(restored.tool_combo.currentData(), TOOL_ELLIPSE)
        self.assertEqual(restored.canvas._tool, TOOL_ELLIPSE)
        self.assertEqual(restored.blur_slider.value(), 175)
        self.assertEqual(restored.blur_value.text(), "175")
        self.assertEqual(restored.mosaic_slider.value(), 123)
        self.assertEqual(restored.mosaic_value.text(), "123")
        self.assertFalse(restored._preview_timer.isActive())
        self.assertFalse(restored._undo_stack)

    def test_crop_aspect_constrains_drag(self) -> None:
        canvas = SelectionCanvas()
        canvas.set_image(QImage(400, 300, QImage.Format.Format_RGB32))
        canvas.set_tool(TOOL_RECTANGLE)
        canvas.set_selection_aspect(16.0 / 9.0)

        end = canvas._constrained_end(QPointF(20, 30), QPointF(220, 100))

        self.assertAlmostEqual((end.x() - 20) / (end.y() - 30), 16.0 / 9.0)

        edge = canvas._constrained_end(QPointF(380, 280), QPointF(400, 200))
        self.assertAlmostEqual(abs((edge.x() - 380) / (edge.y() - 280)), 16.0 / 9.0)
        self.assertLessEqual(edge.x(), 400)

    def test_canvas_keeps_at_least_50_pixels_on_each_side(self) -> None:
        canvas = SelectionCanvas()
        for width, height in ((120, 80), (80, 120), (100, 100)):
            canvas.set_image(QImage(width, height, QImage.Format.Format_RGB32))
            for size in ((560, 420), (900, 700), (600, 900)):
                canvas.resize(*size)
                rect = canvas._image_rect()
                margins = (
                    rect.left(), rect.top(),
                    canvas.width() - rect.right(), canvas.height() - rect.bottom(),
                )
                self.assertEqual(min(margins), 50)

    def test_drag_from_margins_clips_selection_to_image(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        window = ImageEditorWindow(self._source_image(root), {}, lambda image, _: image)
        self.addCleanup(window.close)
        window.show()
        QApplication.processEvents()
        canvas = window.canvas
        rect = canvas._image_rect()
        outside = rect.adjusted(-45, -45, 45, 45)
        left = Qt.MouseButton.LeftButton
        QTest.mousePress(canvas, left, pos=outside.topLeft().toPoint())
        QTest.mouseRelease(canvas, left, pos=outside.bottomRight().toPoint())
        self.assertEqual(window._selection_bounds(), window._image.rect())
        self.assertTrue(window.blur_button.isEnabled())
        QTest.mousePress(canvas, left, pos=outside.topLeft().toPoint())
        QTest.mouseRelease(canvas, left, pos=outside.topRight().toPoint())
        self.assertFalse(window.crop_button.isEnabled())
        self.assertFalse(window.mosaic_button.isEnabled())
        QTest.mousePress(canvas, left, pos=rect.center().toPoint())
        QTest.mouseRelease(canvas, left, pos=outside.bottomRight().toPoint())
        window.crop_button.click()
        self.assertEqual(window._crop.bottomRight(), window._image.rect().bottomRight())
        self.assertEqual(window._output_image, window._image.copy(window._crop))

    def test_overhanging_curves_keep_their_shape(self) -> None:
        canvas = SelectionCanvas()
        canvas.set_image(QImage(120, 80, QImage.Format.Format_RGB32))
        for tool in (TOOL_ELLIPSE, TOOL_FREEHAND):
            canvas.set_tool(tool)
            canvas._start = QPointF(-40, 0)
            canvas._points = [QPointF(-40, 0), QPointF(40, 40), QPointF(-40, 80)]
            canvas._update_selection(QPointF(40, 80))
            path = canvas.selection_path()
            self.assertTrue(path.contains(QPointF(1, 25)))
            self.assertFalse(path.contains(QPointF(-1, 40)))
            self.assertFalse(path.contains(QPointF(39, 5)))
            self.assertEqual(path.boundingRect().left(), 0)

    def test_one_drag_supports_all_actions_for_each_shape(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        window = ImageEditorWindow(self._source_image(root), {}, lambda image, _: image)
        self.addCleanup(window.close)
        window.show()
        QApplication.processEvents()
        canvas = window.canvas
        self.assertEqual(window.tool_combo.count(), 3)
        for shape in (TOOL_RECTANGLE, TOOL_ELLIPSE, TOOL_FREEHAND):
            with self.subTest(shape=shape):
                window.tool_combo.setCurrentIndex(window.tool_combo.findData(shape))
                self.assertEqual(window.aspect_combo.isEnabled(), shape != TOOL_FREEHAND)
                center = canvas.rect().center()
                offset = QPointF(60, 40).toPoint()
                QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=center - offset)
                QTest.mouseMove(canvas, center + QPointF(60, -40).toPoint())
                QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=center + offset)
                path = canvas.selection_path()
                bounds = path.boundingRect().toAlignedRect()
                self.assertFalse(bounds.isEmpty())
                for button in (window.blur_button, window.crop_button, window.mosaic_button):
                    self.assertTrue(button.isEnabled())
                    button.click()
                    self.assertEqual(canvas.selection_path(), path)
                self.assertEqual(window._output_image, window._image.copy(bounds))
                window.clear_button.click()
                self.assertFalse(window.crop_button.isEnabled())
                self.assertTrue(window.crop_enabled.isChecked())
                window.reset_button.click()

    def test_freehand_selection_closes_the_drawn_loop(self) -> None:
        canvas = SelectionCanvas()
        canvas.set_image(QImage(200, 120, QImage.Format.Format_RGB32))
        canvas.set_tool(TOOL_FREEHAND)
        canvas._start = QPointF(10, 10)
        canvas._points = [QPointF(10, 10), QPointF(100, 10), QPointF(50, 80)]

        canvas._update_selection(QPointF(50, 80))

        self.assertTrue(canvas.selection_path().contains(QPointF(50, 30)))

    def test_undo_blur_restores_selection_for_reediting(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        window = ImageEditorWindow(self._source_image(root), {}, lambda image, _: image)
        self.addCleanup(window.close)
        canvas = window.canvas
        for shape in (TOOL_RECTANGLE, TOOL_ELLIPSE, TOOL_FREEHAND):
            with self.subTest(shape=shape):
                window.tool_combo.setCurrentIndex(window.tool_combo.findData(shape))
                canvas._start = QPointF(-10, 10)
                canvas._points = [canvas._start, QPointF(60, 10), QPointF(60, 60)]
                canvas._update_selection(QPointF(60, 60))
                outline = canvas.selection_outline()
                window.blur_button.click()
                window.clear_button.click()
                window.tool_combo.setCurrentIndex(0)
                window.undo_button.click()
                self.assertEqual(window._image, window._original)
                self.assertEqual(window.tool_combo.currentData(), shape)
                self.assertEqual(canvas.selection_outline(), outline)
                self.assertTrue(window.blur_slider.isEnabled())
                self.assertTrue(window.mosaic_button.isEnabled())
                self.assertFalse(window.undo_button.isEnabled())

    def test_effect_changes_only_selected_area_and_supports_undo(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            source = self._source_image(directory)
            window = ImageEditorWindow(source, {}, lambda image, _path: QImage(image))
            self.addCleanup(window.close)
            path = QPainterPath()
            path.addRect(QRectF(20, 20, 40, 40))
            window.canvas._selection = path
            before = window._image.pixelColor(5, 5)

            window._apply_mosaic()

            self.assertEqual(window._image.pixelColor(5, 5), before)
            self.assertTrue(window.undo_button.isEnabled())
            window._undo()
            self.assertEqual(window._image, window._original)

    def test_crop_can_be_disabled_and_replaced_after_effects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "contrast.jpg"
            image = QImage(120, 80, QImage.Format.Format_RGB32)
            image.fill(Qt.GlobalColor.black)
            for y in range(80):
                image.setPixelColor(55, y, QColor("white"))
            self.assertTrue(image.save(str(source)))
            window = ImageEditorWindow(source, {}, lambda image, path: QImage(image))
            self.addCleanup(window.close)
            window.show()

            def select(x, y, width, height):
                window.canvas._start = QPointF(x, y)
                window.canvas._update_selection(QPointF(x + width, y + height))

            select(30, 10, 60, 60)
            window.crop_button.click()
            QApplication.processEvents()
            self.assertEqual(window._image, window._original)
            select(40, 20, 32, 16)
            window.mosaic_button.click()
            select(40, 40, 32, 16)
            window.blur_button.click()
            edited = QImage(window._image)
            for y in (25, 45):
                self.assertNotEqual(edited.pixel(55, y), window._original.pixel(55, y))
            self.assertEqual(window._output_image, edited.copy(30, 10, 60, 60))
            window.crop_enabled.click()
            self.assertEqual(window._output_image, edited)
            window.crop_enabled.click()
            self.assertEqual(window._output_image, edited.copy(30, 10, 60, 60))
            select(5, 5, 110, 70)
            window.crop_button.click()
            self.assertEqual(window._output_image, edited.copy(5, 5, 110, 70))
            output = Path(directory) / "cropped.png"
            with (
                patch.object(QApplication, "clipboard") as clipboard,
                patch.object(QFileDialog, "getSaveFileName", return_value=(str(output), "")),
            ):
                window.copy_button.click()
                window.save_button.click()
            copied = clipboard.return_value.setPixmap.call_args.args[0].toImage()
            self.assertEqual(copied, window._output_image)
            self.assertEqual(QImage(str(output)), window._output_image)
            window.reset_button.click()
            self.assertEqual(window._output_image, window._original)
            self.assertFalse(window.crop_enabled.isEnabled())
            window.undo_button.click()
            self.assertEqual(window._output_image, edited.copy(5, 5, 110, 70))
            window.undo_button.click()
            self.assertEqual(window._output_image, edited.copy(30, 10, 60, 60))

    def test_editor_copy_applies_configured_tags_and_posted_status(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app_paths, "app_root", return_value=root))
        self.enterContext(patch.object(MainWindow, "_start_next_thumbnail_job"))
        main = MainWindow()
        self.addCleanup(main.close)
        source = self._source_image(root)
        tag = main.tag_store.create_tag("Shared", "#123456", None, {})
        main.settings.set_copy_behavior(CopyBehaviorSettings())
        main._open_image_editor_for_image(ImageFile(path=source, root=root))
        editor = main.image_editor_windows[source]
        with patch.object(QApplication, "clipboard"):
            editor.copy_button.click()
            self.assertFalse(main.tag_store.image_status(source).posted)
            self.assertEqual(main.tag_store.image_tag_ids(source), [])
            main.settings.set_copy_behavior(
                CopyBehaviorSettings(mark_posted_on_copy=True, auto_tag_ids=[tag.id])
            )
            editor.copy_button.click()
            self.assertTrue(main.tag_store.image_status(source).posted)
            self.assertEqual(main.tag_store.image_tag_ids(source), [tag.id])

    def test_strong_blur_reaches_farther_than_previous_maximum(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        window = ImageEditorWindow(self._source_image(root), {}, lambda image, _: image)
        self.addCleanup(window.close)
        window.blur_slider.setValue(300)
        image = QImage(600, 20, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.black)
        for y in range(image.height()):
            for x in range(300, image.width()):
                image.setPixelColor(x, y, QColor("white"))
        previous = window._gaussian_blur(image, 30)
        strong = window._gaussian_blur(image, window.blur_slider.value())
        self.assertEqual(previous.pixelColor(200, 10).red(), 0)
        self.assertGreater(strong.pixelColor(200, 10).red(), 30)

    def test_live_effect_preview_switch_cancel_and_commit(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "edge.png"
        image = QImage(120, 80, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.black)
        for y in range(80):
            image.setPixelColor(55, y, QColor("white"))
        self.assertTrue(image.save(str(source)))
        window = ImageEditorWindow(source, {}, lambda image, _: image)
        self.addCleanup(window.close)
        window.show()
        window.activateWindow()
        QApplication.processEvents()
        canvas = window.canvas
        canvas._start = QPointF(20, 10)
        canvas._update_selection(QPointF(100, 70))
        window.crop_button.click()
        before = window._output_image
        window.blur_slider.setValue(20)
        self._wait_for_preview(lambda: window._output_image != before)
        self.assertNotEqual(canvas._image, image)
        self.assertNotEqual(window._output_image, before)
        self.assertEqual(window._image, image)
        self.assertFalse(window.copy_button.isEnabled())
        self.assertFalse(window.save_button.isEnabled())
        window.mosaic_slider.setValue(10)
        mosaic = window._mosaic(before, 10)
        self._wait_for_preview(lambda: window._output_image == mosaic)
        window.cancel_preview_button.click()
        self.assertEqual(window._output_image, before)
        self.assertEqual(canvas._image, image)
        self.assertTrue(window.copy_button.isEnabled())
        window.blur_slider.setValue(25)
        QTest.keyClick(window.blur_slider, Qt.Key.Key_Escape)
        self.assertFalse(window._preview_timer.isActive())
        self.assertEqual(window._output_image, before)
        self.assertEqual(len(window._undo_stack), 1)
        window.blur_slider.setValue(30)
        window.blur_slider.setValue(40)
        expected_blur = window._gaussian_blur(before, 40).convertToFormat(before.format())
        self._wait_for_preview(lambda: window._output_image == expected_blur)
        preview = window._output_image
        window.blur_button.click()
        self.assertEqual(window._output_image, preview)
        self.assertEqual(len(window._undo_stack), 2)
        window.mosaic_slider.setValue(12)
        window.clear_button.click()
        self.assertFalse(window._preview_timer.isActive())
        self.assertEqual(window._output_image, preview)
        window.undo_button.click()
        self.assertEqual(window._output_image, before)

    def test_new_selection_commits_preview_once_and_allows_undo(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        source = root / "edge.png"
        image = QImage(120, 80, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.black)
        for y in range(80):
            image.setPixelColor(55, y, QColor("white"))
        self.assertTrue(image.save(str(source)))
        window = ImageEditorWindow(source, {}, lambda image, _: image)
        self.addCleanup(window.close)
        window.show()
        QApplication.processEvents()
        canvas = window.canvas
        left = Qt.MouseButton.LeftButton
        start = canvas._image_rect().topLeft().toPoint() + QPointF(10, 10).toPoint()
        for slider in (window.blur_slider, window.mosaic_slider):
            canvas._start = QPointF(20, 10)
            canvas._update_selection(QPointF(100, 70))
            slider.setValue(20)
            if slider is window.blur_slider:
                before = window._output_image
                self._wait_for_preview(lambda: window._output_image != before)
                preview = window._output_image
                QTest.mouseClick(canvas, left, pos=start)
                self.assertEqual(window._image, preview)
            else:
                # Start the next drag before the preview timer fires.
                QTest.mousePress(canvas, left, pos=start)
                QTest.mouseRelease(canvas, left, pos=canvas.rect().center())
                self.assertTrue(window.blur_button.isEnabled())
            self.assertFalse(window._preview_timer.isActive())
            self.assertNotEqual(window._image, image)
            self.assertEqual(len(window._undo_stack), 1)
            window.undo_button.click()
            self.assertEqual(window._image, image)
            self.assertEqual(canvas.selection_path().boundingRect(), QRectF(20, 10, 80, 60))
            self.assertTrue(window.blur_slider.isEnabled())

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
