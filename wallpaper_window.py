"""
wallpaper_window.py — Frameless Qt widget that lives behind desktop icons.

Migrates the display side of Wallpaper/wallpaper.cpp:

  C++ original                          Python equivalent
  ─────────────────────────────────     ────────────────────────────────────
  QWebEngineView (shows HTML pages)  →  QLabel (images) / QVideoWidget (video)
  SetParent(viewId, workerW)         →  desktop_win32.embed_hwnd()
  SetWindowPos(HWND_TOP, NOACTIVATE) →  same, called inside embed_hwnd()
  view->showFullScreen()             →  set_screen() resizes to screen geometry
  fillButton / firstButton …         →  set_screen(screen_index)

The hover-hook (WH_MOUSE_LL) from the C++ version is intentionally omitted:
desktop-embedded windows receive mouse events naturally after SetParent without
the message-blocking behaviour noted in the original README.
"""

import os
import sys
import logging

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.append(_HERE)

from PyQt6.QtCore    import Qt, QUrl
from PyQt6.QtGui     import QPixmap, QGuiApplication
from PyQt6.QtWidgets import QWidget, QLabel, QStackedWidget, QVBoxLayout
from PyQt6.QtMultimedia        import QMediaPlayer, QAudioOutput
from PyQt6.QtMultimediaWidgets import QVideoWidget

import desktop_win32

log = logging.getLogger(__name__)

# File extensions treated as video
_VIDEO_EXTS = {".mp4", ".webm", ".avi", ".mov", ".mkv", ".gif"}


class WallpaperWindow(QWidget):
    """
    Frameless, focus-transparent window rendered behind the desktop icons.

    Usage::

        win = WallpaperWindow()
        win.set_screen(0)      # position on primary monitor
        win.embed()            # reparent under WorkerW
        win.set_image(path)    # display a still image
        # or
        win.set_video(path)    # play a video / animated file
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        # Frameless, always-on-bottom-of-Z, no taskbar entry
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnBottomHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground,    False)

        # ------------------------------------------------------------------
        # Stacked layout: page 0 = image label, page 1 = video widget
        # ------------------------------------------------------------------
        self._stack = QStackedWidget(self)

        self._image_label = QLabel(self._stack)
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setStyleSheet("background-color: black;")
        self._stack.addWidget(self._image_label)   # index 0

        self._video_widget = QVideoWidget(self._stack)
        self._stack.addWidget(self._video_widget)  # index 1

        self._player       = QMediaPlayer(self)
        self._audio_output = QAudioOutput(self)
        self._player.setAudioOutput(self._audio_output)
        self._player.setVideoOutput(self._video_widget)
        self._player.mediaStatusChanged.connect(self._on_media_status)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._stack)
        self.setLayout(layout)

        self._screen_index = 0
        self._embedded     = False
        self._target_geo   = None   # QRect — set by set_screen(), applied via Win32 after embed

    # ------------------------------------------------------------------
    # Screen positioning (replaces fillButton / firstButton / secondButton)
    # ------------------------------------------------------------------

    def set_screen(self, screen_index: int) -> None:
        """
        Resize and position the window to cover the geometry of screen
        *screen_index*.  Pass -1 to span all screens.

        Mirrors:
          on_fillButton_clicked()  → set_screen(-1)
          on_firstButton_clicked() → set_screen(0)
          on_secondButton_clicked()→ set_screen(1)
        """
        
        screen = self.screen()
        log.info("set_screen called with index:%s, %s", screen.name(), screen.geometry());

        self._screen_index = screen_index
        screens = QGuiApplication.screens()
        geoScreen = None

        if screen_index < 0:
            # Span all monitors — use the virtual desktop geometry
            geoScreen = QGuiApplication.primaryScreen()
            geo = geoScreen.virtualGeometry()
        elif screen_index < len(screens):
            geoScreen = screens[len(screens) -1 - screen_index]
            geo = geoScreen.geometry()
        else:
            log.warning("Screen index %d out of range, falling back to primary", screen_index)
            geoScreen = QGuiApplication.primaryScreen()
            geo = geoScreen.geometry()

        log.info("Setting screen geometry to:%s, %s",geoScreen.name(), geo);
        self._target_geo = geo

        # Always apply the size — Qt handles resize fine for top-level windows.
        self.resize(geo.width(), geo.height())
        self._stack.setGeometry(0, 0, geo.width(), geo.height())

        # Position: Qt's setGeometry/move can be clamped by the OS when the
        # target coordinates are negative or outside the current monitor set.
        # After SetParent the coordinate origin shifts to the WorkerW client
        # area, so we use Win32 MoveWindow directly instead (see embed()).
        if self._embedded:
            self._apply_win32_position_with_geo()

        log.debug("WallpaperWindow target geometry %s (embedded=%s)", geo, self._embedded)

    # ------------------------------------------------------------------
    # Content setters
    # ------------------------------------------------------------------

    def set_image_center_scale(self, path: str, width: int, height: int) -> None:
        """
        Display a still image centered and scaled to fill (width, height)
        while preserving aspect ratio, using nearest-exact upscaling and
        center cropping (matching ComfyUI ImageScale node behavior).

        This is useful for showing the current wallpaper before a new one
        is generated, using the target output dimensions.
        """
        if not os.path.isfile(path):
            log.error("Image file not found: %s", path)
            return

        ext = os.path.splitext(path)[1].lower()
        if ext in _VIDEO_EXTS:
            self.set_video(path)
            return

        pixmap = QPixmap(path)
        if pixmap.isNull():
            log.error("Failed to load pixmap: %s", path)
            return

        # Center crop logic (matching ComfyUI's common_upscale with crop="center")
        old_width = pixmap.width()
        old_height = pixmap.height()
        old_aspect = old_width / old_height
        new_aspect = width / height

        x = 0
        y = 0
        crop_width = old_width
        crop_height = old_height

        if old_aspect > new_aspect:
            # Image is wider than target - crop horizontally
            crop_width = round(old_height * new_aspect)
            x = round((old_width - crop_width) / 2)
        elif old_aspect < new_aspect:
            # Image is taller than target - crop vertically
            crop_height = round(old_width / new_aspect)
            y = round((old_height - crop_height) / 2)

        # Crop the center portion if needed
        if x > 0 or y > 0:
            pixmap = pixmap.copy(x, y, crop_width, crop_height)

        # Scale with nearest-exact (FastTransformation = nearest-neighbor)
        scaled = pixmap.scaled(
            width, height,
            Qt.AspectRatioMode.IgnoreAspectRatio,  # Already cropped to match aspect
            Qt.TransformationMode.FastTransformation,  # nearest-exact
        )

        # Set background to black and center the scaled image
        self._image_label.setStyleSheet("background-color: black;")
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setPixmap(scaled)
        self._stack.setCurrentIndex(0)
        log.info("Wallpaper image set (center-scale %dx%d, nearest-exact): %s", width, height, path)

    def set_image(self, path: str) -> None:
        """Display a still image (any format supported by QPixmap)."""
        if not os.path.isfile(path):
            log.error("Image file not found: %s", path)
            return

        ext = os.path.splitext(path)[1].lower()
        if ext in _VIDEO_EXTS:
            self.set_video(path)
            return

        pixmap = QPixmap(path)
        if pixmap.isNull():
            log.error("Failed to load pixmap: %s", path)
            return

        print("Original pixmap size:", pixmap.size())
        print("Window size:", self.size())

        # Scale to fill window while preserving aspect ratio
        scaled = pixmap.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )


        self._image_label.setPixmap(scaled)
        self._stack.setCurrentIndex(0)
        log.info("Wallpaper image set: %s", path)

    def set_video(self, path: str) -> None:
        """Play a video file on loop as the wallpaper."""
        if not os.path.isfile(path):
            log.error("Video file not found: %s", path)
            return

        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(path))
        self._stack.setCurrentIndex(1)
        self._player.play()
        log.info("Wallpaper video set: %s", path)

    # ------------------------------------------------------------------
    # Win32 embedding
    # ------------------------------------------------------------------

    def set_visible(self, visible: bool) -> None:
        """
        Show or hide the wallpaper window.

        After embed(), the window is a Win32 child of WorkerW and Qt's
        hide()/show() no longer propagate through Win32's visibility system.
        We therefore call ShowWindow() via ctypes directly when embedded;
        fall back to the normal Qt path otherwise.
        """
        if visible:
            desktop_win32.show_worker_w(True)
            # desktop_win32.show_hwnd(int(self.winId()), visible)
            # self.embed()
            # self.resize(self._target_geo.width(), self._target_geo.height())
            # self._stack.setGeometry(0, 0, self._target_geo.width(), self._target_geo.height())
            # self._apply_win32_position_with_geo()
        else:
            # self._apply_win32_position(0, 0, 100, 100)
            # self.unembed()
            # desktop_win32.show_hwnd(int(self.winId()), False)
            # desktop_win32.repaint_shell_defview()
            desktop_win32.show_worker_w(False)
            # self.resize(100, 100)
            # self._stack.setGeometry(0, 0, 100,100)

    def embed(self) -> None:
        """
        Re-parent this window under the WorkerW desktop layer so it appears
        behind the desktop icons.  Must be called after show().

        Mirrors the SetParent + SetWindowPos block in Wallpaper::Wallpaper().
        """
        self.show()
        worker_w = desktop_win32.get_worker_w()
        if not worker_w:
            log.error("Could not obtain WorkerW handle — embedding skipped")
            return

        desktop_win32.show_worker_w(True)
        desktop_win32.embed_hwnd(int(self.winId()), worker_w)
        self._embedded = True
        log.info("WallpaperWindow embedded under WorkerW (hwnd=%d)", worker_w)

        # Now that SetParent has shifted the coordinate origin to WorkerW's
        # client area, apply the correct position via Win32 directly.
        # Qt's setGeometry/move would be clamped by the Qt/OS geometry manager
        # for negative or off-screen virtual-desktop coordinates.
        self._apply_win32_position_with_geo()

    def unembed(self) -> None:
        """
        Reverse of embed(): detach this window from the WorkerW desktop layer
        and restore it as a normal top-level Qt window.

        After this call the window is visible on screen as a regular floating
        window.  Call embed() again to re-attach it to the desktop.
        """
        if not self._embedded:
            log.debug("unembed() called but window is not embedded — no-op")
            return

        hwnd = int(self.winId())
        desktop_win32.unembed_hwnd(hwnd)
        self._embedded = False
        log.info("WallpaperWindow unembedded (hwnd=%d)", hwnd)

        # Re-apply Qt window flags; after SetParent(NULL) they may have been
        # overridden by the OS style change.
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnBottomHint
        )

        # Restore position and size via Qt (now safe — window is top-level again).
        if self._target_geo is not None:
            geo = self._target_geo
            self.setGeometry(geo)

        self.show()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _on_media_status(self, status: QMediaPlayer.MediaStatus) -> None:
        """Loop video playback when it reaches the end."""
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._player.setPosition(0)
            self._player.play()

    def _apply_win32_position_with_geo(self) -> None:
        """Helper to apply the current _target_geo via Win32 MoveWindow."""
        if self._target_geo is None:
            return
        geo = self._target_geo
        self._apply_win32_position(
            geo.x(),
            geo.y(),
            geo.width(),
            geo.height(),
        )
        log.debug("Win32 position applied: %s", geo)

    def _apply_win32_position(self, x, y, width, height) -> None:
        """
        Position this window at `_target_geo` using Win32 MoveWindow directly.

        After SetParent, child-window coordinates are relative to the WorkerW
        client area, not the virtual desktop.  Qt's geometry system does not
        know about this shift and can clamp or reject negative/off-screen
        coordinates.  Calling MoveWindow via ctypes bypasses that entirely.
        """
        if not self._embedded:
            return
        worker_w = desktop_win32.get_worker_w()
        if not worker_w:
            return
        desktop_win32.position_child_at_screen(
            int(self.winId()),
            worker_w,
            x, y,
            width, height,
        )
