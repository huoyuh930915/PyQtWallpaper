"""
Unit tests for WallpaperWindow.set_image_center_scale()
"""

import sys
import os
import pytest
from unittest.mock import MagicMock, patch

# Add PyQtWallpaper to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QPixmap

from wallpaper_window import WallpaperWindow


@pytest.fixture(scope="module")
def qapp():
    """Create QApplication instance for the test module."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    yield app
    # Don't quit app here as other tests might need it


class TestSetImageCenterScale:
    """Tests for WallpaperWindow.set_image_center_scale method."""

    def test_set_image_center_scale_loads_image(self, qapp):
        """Test that set_image_center_scale loads and scales an image correctly."""
        # Arrange
        window = WallpaperWindow()
        test_image_path = r"H:\sd-workspace\src-image\_(з」∠)__绘之音_20250331115930_128798275_p0.jpg"
        width = 1080
        height = 1920
        window.set_screen(0)
        window.embed()

        # Verify test image exists
        assert os.path.isfile(test_image_path), f"Test image not found: {test_image_path}"

        # Act
        window.set_image_center_scale(test_image_path, width, height)

        # Assert
        pixmap = window._image_label.pixmap()
        assert pixmap is not None, "Pixmap should not be None after setting image"
        assert not pixmap.isNull(), "Pixmap should not be null"

        # Verify scaled dimensions are within bounds while preserving aspect ratio
        assert pixmap.width() <= width, f"Scaled width {pixmap.width()} exceeds target {width}"
        assert pixmap.height() <= height, f"Scaled height {pixmap.height()} exceeds target {height}"
        assert pixmap.width() > 0, "Scaled width should be positive"
        assert pixmap.height() > 0, "Scaled height should be positive"

        # Verify stack shows image page
        assert window._stack.currentIndex() == 0, "Stack should show image page (index 0)"

        # Keep window running until terminal exits
        QApplication.instance().exec()

    def test_set_image_center_scale_preserves_aspect_ratio(self, qapp):
        """Test that scaling preserves the original aspect ratio."""
        window = WallpaperWindow()
        test_image_path = r"H:\sd-workspace\src-image\_(з」∠)__绘之音_20250331115930_128798275_p0.jpg"
        width = 1080
        height = 1920

        # Load original to get its dimensions
        original = QPixmap(test_image_path)
        assert not original.isNull(), "Failed to load original image"

        original_ratio = original.width() / original.height()

        # Act
        window.set_image_center_scale(test_image_path, width, height)

        # Assert - aspect ratio should be preserved
        scaled_pixmap = window._image_label.pixmap()
        scaled_ratio = scaled_pixmap.width() / scaled_pixmap.height()

        # Allow small floating point tolerance
        tolerance = 0.01
        assert abs(original_ratio - scaled_ratio) < tolerance, \
            f"Aspect ratio changed: original={original_ratio:.4f}, scaled={scaled_ratio:.4f}"

        window.close()

    def test_set_image_center_scale_missing_file(self, qapp, caplog):
        """Test that missing file is handled gracefully."""
        window = WallpaperWindow()
        fake_path = r"H:\nonexistent\fake_image.jpg"

        # Act - should not raise, just log error
        window.set_image_center_scale(fake_path, 1080, 1920)

        # Assert - pixmap should be None or null
        pixmap = window._image_label.pixmap()
        assert pixmap is None or pixmap.isNull(), "Pixmap should be None/null for missing file"

        window.close()

    def test_set_image_center_scale_sets_black_background(self, qapp):
        """Test that background is set to black."""
        window = WallpaperWindow()
        test_image_path = r"H:\sd-workspace\src-image\_(з」∠)__绘之音_20250331115930_128798275_p0.jpg"

        # Act
        window.set_image_center_scale(test_image_path, 1080, 1920)

        # Assert
        style = window._image_label.styleSheet()
        assert "black" in style.lower() or "background-color" in style, \
            "Background should be set to black"

        window.close()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
