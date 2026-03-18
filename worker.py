"""
worker.py — QThread worker that runs the ComfyUI pipeline in the background.

Emits:
  image_ready(path: str)   — absolute path to a generated image (or video)
  error_occurred(msg: str) — human-readable error message
  status_changed(msg: str) — progress / informational messages

Optional interval_secs > 0 causes the pipeline to loop continuously, generating
a new image every N seconds (useful for auto-updating desktop wallpapers).
"""

import os
import sys
import json
import logging
from typing import Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.append(_HERE)

from PyQt6.QtCore import QThread, QObject, pyqtSignal, QTimer

from wallpaper_window import WallpaperWindow
import pipeline

# Import wallpaper utility for reading current wallpaper path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "custom_nodes", "huoyuh-comfyui-wallpaper")))
from wallpaper_utils import com_get_wallpaper_path

log = logging.getLogger(__name__)

_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")

# Video file extensions
_VIDEO_EXTS = {".mp4", ".webm", ".avi", ".mov", ".mkv"}


def load_config() -> dict:
    """Load configuration from config.json."""
    if not os.path.isfile(_CONFIG_PATH):
        return {}
    try:
        with open(_CONFIG_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        log.warning("Could not load config: %s", exc)
        return {}


class WorkflowWorker(QThread):
    """Background thread that executes a ComfyUI workflow and emits results."""

    image_ready    = pyqtSignal(str)   # absolute path to generated image/video
    error_occurred = pyqtSignal(str)   # error message string
    status_changed = pyqtSignal(str)   # info / progress messages

    def __init__(
        self,
        workflow_path: str,
        interval_secs: int = 0,
        output_image_width: int = 1080,
        output_image_height: int = 1920,
        parent=None,
    ):
        """
        Parameters
        ----------
        workflow_path       : Absolute path to a ComfyUI workflow JSON.
        interval_secs       : Seconds to wait between pipeline runs.
                              0 (default) = run once then stop.
        output_image_width  : Override injected into WallpaperInputParameters nodes.
        output_image_height : Override injected into WallpaperInputParameters nodes.
        """
        super().__init__(parent)
        self._workflow_path       = workflow_path
        self._interval_secs       = interval_secs
        self._output_image_width   = output_image_width
        self._output_image_height  = output_image_height
        self._running             = True

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def stop(self) -> None:
        """Request the worker loop to stop after the current run finishes."""
        self._running = False

    # ------------------------------------------------------------------
    # QThread entry point
    # ------------------------------------------------------------------

    def run(self) -> None:
        # Initialise ComfyUI nodes once (no-op on subsequent calls)
        try:
            self.status_changed.emit("Initialising ComfyUI nodes …")
            pipeline.init_comfyui_nodes()
        except Exception as exc:
            self.error_occurred.emit(f"Node init failed: {exc}")
            return

        while self._running:
            try:
                self.status_changed.emit(f"Running workflow: {self._workflow_path}")
                image_paths = pipeline.run_workflow_headless(
                    self._workflow_path,
                    output_image_width=self._output_image_width,
                    output_image_height=self._output_image_height,
                )

                if image_paths:
                    for path in image_paths:
                        self.image_ready.emit(path)
                    self.status_changed.emit(
                        f"Done — {len(image_paths)} image(s) generated"
                    )
                else:
                    self.status_changed.emit("Workflow produced no images")

            except Exception as exc:
                log.exception("Pipeline error")
                self.error_occurred.emit(str(exc))

            # One-shot mode: stop after first run
            if self._interval_secs <= 0:
                break

            # Continuous mode: sleep then loop
            self.status_changed.emit(
                f"Next run in {self._interval_secs}s …"
            )
            self.msleep(self._interval_secs * 1000)

        self.status_changed.emit("Worker stopped")


class _ExecuteThread(QThread):
    """Thread to run workflow execution without blocking the UI."""

    def __init__(self, worker: "HeadlessWorker", parent=None):
        super().__init__(parent)
        self._worker = worker

    def run(self) -> None:
        self._worker._execute_workflow()


class HeadlessWorker(QObject):
    """
    Worker class for running ComfyUI workflows in headless (non-UI) mode.

    This worker runs on the main thread using QTimer for scheduling,
    and directly interacts with the WallpaperWindow to display results.

    Signals
    -------
    workflow_started : Emitted when workflow execution begins
    workflow_finished : Emitted when workflow execution completes (success or failure)
    wallpaper_set : Emitted when wallpaper is successfully set (path)
    error : Emitted when an error occurs (message)
    _set_wallpaper_image : Internal signal to set image on main thread
    _set_wallpaper_video : Internal signal to set video on main thread
    """

    workflow_started = pyqtSignal()
    workflow_finished = pyqtSignal()
    wallpaper_set = pyqtSignal(str)
    error = pyqtSignal(str)
    _set_wallpaper_image = pyqtSignal(str)  # Internal: thread-safe image setting
    _set_wallpaper_video = pyqtSignal(str)  # Internal: thread-safe video setting
    _schedule_next_run = pyqtSignal()       # Internal: schedule next run on main thread

    # Delay in milliseconds to wait for wallpaper window repaint
    _REPAINT_DELAY_MS: int = 500

    def __init__(self, wallpaper_window: WallpaperWindow, parent=None):
        super().__init__(parent)
        self._wallpaper_win = wallpaper_window
        self._config: dict = {}
        self._interval_secs: int = 0
        self._timer: Optional[QTimer] = None
        self._current_wallpaper_path: Optional[str] = None
        self._output_width: int = 1080
        self._output_height: int = 1920
        self._exec_thread: Optional[_ExecuteThread] = None

        # Connect internal signals for thread-safe UI updates
        self._set_wallpaper_image.connect(self._wallpaper_win.set_image)
        self._set_wallpaper_video.connect(self._wallpaper_win.set_video)
        self._schedule_next_run.connect(self._do_schedule_next_run)

    def configure(self, config: dict, interval_secs: int = 0) -> None:
        """
        Configure the worker with workflow settings.

        Parameters
        ----------
        config : Configuration dict from config.json.
        interval_secs : Seconds between runs. 0 = run once.
        """
        self._config = config
        self._interval_secs = interval_secs

    def start(self) -> None:
        """Start the workflow execution."""
        self._run_workflow()

    def stop(self) -> None:
        """Stop any scheduled workflow execution."""
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        if self._exec_thread is not None and self._exec_thread.isRunning():
            self._exec_thread.quit()
            self._exec_thread.wait()
            self._exec_thread = None
        self._interval_secs = 0

    def _get_wallpaper_path(self, monitor_idx: int) -> Optional[str]:
        """Get current wallpaper path for the given monitor."""
        try:
            return com_get_wallpaper_path(monitor_idx)
        except Exception as e:
            log.warning("Failed to get current wallpaper: %s", e)
            return None

    def _run_workflow(self) -> None:
        """Prepare and schedule workflow execution after wallpaper repaint."""
        workflow_path = self._config.get("path", "")
        if not workflow_path or not os.path.isfile(workflow_path):
            self.error.emit(f"Workflow file not found: {workflow_path}")
            return

        self._output_width = self._config.get("output_image_width", 1080)
        self._output_height = self._config.get("output_image_height", 1920)

        # ------------------------------------------------------------------
        # Get current wallpaper and display it before running workflow
        # ------------------------------------------------------------------
        layout_idx = self._config.get("layout", 0)
        monitor_idx = 0 if layout_idx <= 1 else layout_idx - 1

        self._current_wallpaper_path = self._get_wallpaper_path(monitor_idx)
        if self._current_wallpaper_path and os.path.isfile(self._current_wallpaper_path):
            log.info("Setting current wallpaper (center-scale %dx%d): %s",
                     self._output_width, self._output_height, self._current_wallpaper_path)
            self._wallpaper_win.set_image_center_scale(
                self._current_wallpaper_path, self._output_width, self._output_height
            )
            # Wait for wallpaper window to repaint before running workflow in a thread
            log.info("Waiting %dms for wallpaper window repaint...", self._REPAINT_DELAY_MS)
            QTimer.singleShot(self._REPAINT_DELAY_MS, self._start_workflow_thread)
        else:
            log.warning("No current wallpaper found at: %s", self._current_wallpaper_path)
            # Run workflow immediately in a thread if no current wallpaper
            self._start_workflow_thread()

    def _start_workflow_thread(self) -> None:
        """Start the workflow execution in a background thread."""
        self._exec_thread = _ExecuteThread(self)
        self._exec_thread.start()

    def _execute_workflow(self) -> None:
        """Execute the workflow after repaint delay."""
        workflow_path = self._config.get("path", "")

        self.workflow_started.emit()

        try:
            log.info("Running workflow: %s", workflow_path)
            image_paths = pipeline.run_workflow_headless(
                workflow_path,
                output_image_width=self._output_width,
                output_image_height=self._output_height,
                current_wallpaper_path=self._current_wallpaper_path,
            )

            if image_paths:
                for path in image_paths:
                    ext = os.path.splitext(path)[1].lower()
                    if ext in _VIDEO_EXTS:
                        self._set_wallpaper_video.emit(path)
                    else:
                        self._set_wallpaper_image.emit(path)
                    log.info("Wallpaper set: %s", path)
                    self.wallpaper_set.emit(path)
            else:
                log.warning("Workflow produced no images")
                self.error.emit("Workflow produced no images")

        except Exception as exc:
            log.exception("Pipeline error: %s", exc)
            self.error.emit(str(exc))

        self.workflow_finished.emit()

        # Schedule next run if interval is set (emit to main thread)
        if self._interval_secs > 0:
            self._schedule_next_run.emit()

    def _do_schedule_next_run(self) -> None:
        """Schedule the next workflow run (called on main thread via signal)."""
        log.info("Scheduling next run in %d seconds …", self._interval_secs)
        if self._timer is None:
            self._timer = QTimer(self)
            self._timer.setSingleShot(True)
            self._timer.timeout.connect(self._run_workflow)
        self._timer.start(self._interval_secs * 1000)
