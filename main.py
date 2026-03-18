"""
main.py — QApplication entry point for PyQtWallpaper.

Bootstraps sys.path, creates the wallpaper display window and the control
window, embeds the display behind the desktop icons, then enters the Qt
event loop.

Usage::

    # UI mode (default)
    cd h:\\sd-workspace\\ComfyUI
    python PyQtWallpaper/main.py

    # Non-UI mode — run workflow from config.json and set wallpaper
    python PyQtWallpaper/main.py --without-ui
"""

import json
import os
import sys
import logging

import logging

# ---------------------------------------------------------------------------
# Parse --without-ui BEFORE ComfyUI's argument parser runs
# ---------------------------------------------------------------------------
_without_ui =  "--without-ui" in sys.argv
if _without_ui:
    sys.argv.remove("--without-ui")

# ---------------------------------------------------------------------------
# sys.path bootstrap — ComfyUI root AND this package dir must be importable
# ---------------------------------------------------------------------------
_HERE       = os.path.dirname(os.path.abspath(__file__))
_COMFY_ROOT = os.path.abspath(os.path.join(_HERE, ".."))
# Insert in reverse priority order so _COMFY_ROOT ends up at index 0.
# Inserting _HERE first, then _COMFY_ROOT on top, ensures ComfyUI's own
# packages (e.g. utils/) are found before any shadow modules that custom
# nodes or other tools may have injected into sys.path.
for _p in (_HERE, _COMFY_ROOT):
    if _p not in sys.path:
        # print(f"Adding {_p} to sys.path")
        sys.path.append(_p)
    elif sys.path[0] != _p and _p == _COMFY_ROOT:
        # Ensure ComfyUI root stays at front even if already present
        sys.path.remove(_p)
        sys.path.insert(0, _p)

# ---------------------------------------------------------------------------
# enable_args_parsing before any comfy.* import
# ---------------------------------------------------------------------------
import comfy.options
comfy.options.enable_args_parsing()

# ---------------------------------------------------------------------------
# Qt imports (after path is set up)
# ---------------------------------------------------------------------------
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore    import Qt, QTimer

from wallpaper_window import WallpaperWindow
from control_window   import ControlWindow
from worker            import HeadlessWorker, load_config

logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(name)s — %(message)s",
)
log = logging.getLogger(__name__)


def main() -> int:
    # High-DPI policy must be set before QApplication is constructed
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("PyQtWallpaper")
    app.setOrganizationName("huoyuh")
    # Prevent the app from quitting when all windows are hidden
    app.setQuitOnLastWindowClosed(False)

    # Create the behind-desktop display window
    wallpaper_win = WallpaperWindow()
    wallpaper_win.set_screen(0)   # default: primary monitor
    wallpaper_win.embed()         # reparent under WorkerW

    if _without_ui:
        # Non-UI mode: load config and run workflow directly
        log.info("Running in non-UI mode")
        config = load_config()

        # Apply layout from config
        layout_idx = config.get("layout", 0)
        # layout -1 = all screens, 0 = primary, 1 = secondary, etc.
        screen_idx = -1 if layout_idx == 0 else layout_idx - 1
        wallpaper_win.set_screen(screen_idx)

        # Get interval (0 = one-shot)
        interval = config.get("interval", 0)

        # Create and configure the headless worker
        worker = HeadlessWorker(wallpaper_win)
        worker.configure(config, interval)

        # Run workflow after a short delay to ensure Qt event loop is ready
        QTimer.singleShot(100, worker.start)

        log.info("PyQtWallpaper started in non-UI mode")
    else:
        # UI mode: show control window
        control_win = ControlWindow(wallpaper_window=wallpaper_win)
        control_win.show()
        log.info("PyQtWallpaper started — use the control window to run a workflow")

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
