"""
control_window.py — Settings window + system-tray icon for PyQtWallpaper.

Python/PyQt6 migration of:
  Wallpaper/wallpaper.cpp  — Wallpaper class
  Wallpaper/wallpaper.ui   — Qt Designer form (350×360 QMainWindow)

Differences / improvements over the C++ original
-------------------------------------------------
* All Win32 embedding is delegated to WallpaperWindow.embed() rather than done
  inline here.
* Layout options are expressed as a QComboBox (All screens / Screen 1 / Screen 2 …)
  rather than fixed radio buttons so any number of monitors is supported.
* A QSpinBox controls auto-regeneration interval (0 = one-shot).
* Config is persisted as config.json in the same directory as this file
  (same keys as original: path, layout; new keys: interval).
"""

import json
import logging
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.append(_HERE)

from PyQt6.QtCore    import Qt, QSize
from PyQt6.QtGui     import QAction, QCloseEvent, QIcon
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QStatusBar,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from wallpaper_window import WallpaperWindow
from worker           import WorkflowWorker

log = logging.getLogger(__name__)

_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.json")
_ICON_PATH   = os.path.join(os.path.dirname(__file__), "..", "Wallpaper", "icon.png")

# Screen layout choices: (label, screen_index passed to WallpaperWindow.set_screen)
_LAYOUTS = [
    ("全屏填充 (所有显示器)", -1),
    ("首屏 (Screen 1)",       0),
    ("次屏 (Screen 2)",       1),
    ("第三屏 (Screen 3)",     2),
]


class ControlWindow(QMainWindow):
    """
    User-facing control panel.  Mirrors the Wallpaper QMainWindow from the
    C++ original but rebuilt in pure Python — no .ui file required.
    """

    def __init__(self, wallpaper_window: WallpaperWindow, parent=None):
        super().__init__(parent)
        self._wallpaper  = wallpaper_window
        self._worker: WorkflowWorker | None = None

        self.setWindowTitle("PyQt Wallpaper Engine")
        self.setFixedSize(QSize(480, 620))

        self._build_ui()
        self._setup_tray()
        self._load_config()

    # ------------------------------------------------------------------
    # UI construction (replaces wallpaper.ui)
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setSpacing(12)
        root.setContentsMargins(16, 16, 16, 16)

        # Title
        title = QLabel("PyQt Wallpaper Engine — ComfyUI AI Wallpaper")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 15px; font-weight: bold;")
        root.addWidget(title)

        # --- Workflow file row ---
        root.addWidget(QLabel("工作流文件 / Workflow JSON:"))
        path_row = QHBoxLayout()
        self._path_edit = QLineEdit()
        self._path_edit.setPlaceholderText("user/default/workflows/*.json")
        browse_btn = QPushButton("浏览 …")
        browse_btn.setFixedWidth(80)
        browse_btn.clicked.connect(self._on_browse)
        path_row.addWidget(self._path_edit)
        path_row.addWidget(browse_btn)
        root.addLayout(path_row)

        # --- Layout selection row ---
        layout_row = QHBoxLayout()
        layout_row.addWidget(QLabel("布局："))
        self._layout_combo = QComboBox()
        for label, _ in _LAYOUTS:
            self._layout_combo.addItem(label)
        self._layout_combo.currentIndexChanged.connect(self._on_layout_changed)
        layout_row.addWidget(self._layout_combo)
        layout_row.addStretch()
        root.addLayout(layout_row)

        # --- Auto-generate interval row ---
        interval_row = QHBoxLayout()
        interval_row.addWidget(QLabel("自动更新间隔（秒，0 = 单次）："))
        self._interval_spin = QSpinBox()
        self._interval_spin.setRange(0, 86400)
        self._interval_spin.setValue(0)
        self._interval_spin.setFixedWidth(80)
        interval_row.addWidget(self._interval_spin)
        interval_row.addStretch()
        root.addLayout(interval_row)

        # --- Output dimensions row ---
        dim_row = QHBoxLayout()
        dim_row.addWidget(QLabel("输出宽度 / Width:"))
        self._width_spin = QSpinBox()
        self._width_spin.setRange(64, 8192)
        self._width_spin.setSingleStep(8)
        self._width_spin.setValue(1080)
        self._width_spin.setFixedWidth(90)
        dim_row.addWidget(self._width_spin)
        dim_row.addSpacing(16)
        dim_row.addWidget(QLabel("输出高度 / Height:"))
        self._height_spin = QSpinBox()
        self._height_spin.setRange(64, 8192)
        self._height_spin.setSingleStep(8)
        self._height_spin.setValue(1920)
        self._height_spin.setFixedWidth(90)
        dim_row.addWidget(self._height_spin)
        dim_row.addStretch()
        root.addLayout(dim_row)

        # --- Positive prompt row ---
        root.addWidget(QLabel("正向提示词 / Positive Prompt:"))
        self._positive_edit = QTextEdit()
        self._positive_edit.setPlaceholderText("a beautiful landscape, high quality, 8k …")
        self._positive_edit.setFixedHeight(72)
        root.addWidget(self._positive_edit)

        # --- Negative prompt row ---
        root.addWidget(QLabel("负向提示词 / Negative Prompt:"))
        self._negative_edit = QTextEdit()
        self._negative_edit.setPlaceholderText("blurry, low quality, watermark, text …")
        self._negative_edit.setFixedHeight(72)
        root.addWidget(self._negative_edit)

        # --- Action buttons ---
        btn_row = QHBoxLayout()
        self._generate_btn = QPushButton("▶  立即生成 / Generate Now")
        self._generate_btn.setStyleSheet(
            "background-color: #e07b00; color: white; border-radius: 5px;"
            "padding: 6px 12px; font-size: 13px;"
        )
        self._generate_btn.clicked.connect(self._on_generate)

        self._stop_btn = QPushButton("■  停止 / Stop")
        self._stop_btn.setStyleSheet(
            "background-color: #555; color: white; border-radius: 5px;"
            "padding: 6px 12px; font-size: 13px;"
        )
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._on_stop)

        self._toggle_wallpaper_btn = QPushButton("👁  隐藏壁纸 / Hide Wallpaper")
        self._toggle_wallpaper_btn.setStyleSheet(
            "background-color: #2a6099; color: white; border-radius: 5px;"
            "padding: 6px 12px; font-size: 13px;"
        )
        self._toggle_wallpaper_btn.clicked.connect(self._on_toggle_wallpaper)

        btn_row.addWidget(self._generate_btn)
        btn_row.addWidget(self._stop_btn)
        root.addLayout(btn_row)

        # --- Wallpaper visibility row ---
        vis_row = QHBoxLayout()
        vis_row.addWidget(self._toggle_wallpaper_btn)
        vis_row.addStretch()
        root.addLayout(vis_row)

        # Status bar
        self._status_bar = QStatusBar()
        self.setStatusBar(self._status_bar)
        self._status_bar.showMessage("Ready")

    # ------------------------------------------------------------------
    # System tray (mirrors createActions + createMenu from wallpaper.cpp)
    # ------------------------------------------------------------------

    def _setup_tray(self) -> None:
        icon = QIcon(_ICON_PATH) if os.path.isfile(_ICON_PATH) else QIcon()

        self._tray = QSystemTrayIcon(icon, self)
        self._tray.setToolTip("PyQt Wallpaper Engine")
        self._tray.activated.connect(self._on_tray_activated)

        menu = QMenu()
        menu.setStyleSheet("QMenu { color: black; border-bottom: 1px solid #ccc; }")

        show_action = QAction("显示程序", self)
        show_action.triggered.connect(self.show)
        menu.addAction(show_action)

        exit_action = QAction("退出程序", self)
        exit_action.triggered.connect(self._on_exit)
        menu.addAction(exit_action)

        self._tray.setContextMenu(menu)
        self._tray.show()

    # ------------------------------------------------------------------
    # Slots
    # ------------------------------------------------------------------

    def _on_browse(self) -> None:
        """Open file-chooser for a workflow JSON (mirrors on_path_button_clicked)."""
        wf_dir = os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "user", "default", "workflows"
        )
        path, _ = QFileDialog.getOpenFileName(
            self, "选择工作流文件", wf_dir, "Workflow JSON (*.json)"
        )
        if path:
            self._path_edit.setText(path)

    def _on_layout_changed(self, index: int) -> None:
        """Apply new screen geometry immediately if wallpaper is visible."""
        _, screen_idx = _LAYOUTS[index]
        print("Before Window size:", self._wallpaper.size())
        self._wallpaper.set_screen(screen_idx)
        print("After Window size:", self._wallpaper.size())
        self._save_config()

    def _on_generate(self) -> None:
        """Start the pipeline worker."""
        workflow_path = self._path_edit.text().strip()
        if not workflow_path or not os.path.isfile(workflow_path):
            QMessageBox.warning(self, "错误", f"工作流文件不存在:\n{workflow_path}")
            return

        self._save_config()
        self._stop_worker()

        interval = self._interval_spin.value()
        self._worker = WorkflowWorker(
            workflow_path,
            interval_secs=interval,
            output_image_width=self._width_spin.value(),
            output_image_height=self._height_spin.value(),
            parent=self,
        )
        self._worker.image_ready.connect(self._on_image_ready)
        self._worker.error_occurred.connect(self._on_worker_error)
        self._worker.status_changed.connect(self._status_bar.showMessage)
        self._worker.finished.connect(self._on_worker_finished)

        self._generate_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._worker.start()

    def _on_stop(self) -> None:
        self._stop_worker()

    def _on_toggle_wallpaper(self) -> None:
        """Show or hide the behind-desktop wallpaper window."""
        self._wallpaper_visible = not getattr(self, "_wallpaper_visible", True)
        self._wallpaper.set_visible(self._wallpaper_visible)
        if self._wallpaper_visible:
            self._toggle_wallpaper_btn.setText("👁  隐藏壁纸 / Hide Wallpaper")
        else:
            self._toggle_wallpaper_btn.setText("👁  显示壁纸 / Show Wallpaper")

    def _on_image_ready(self, path: str) -> None:
        """Apply the generated image/video as the desktop wallpaper."""
        ext = os.path.splitext(path)[1].lower()
        video_exts = {".mp4", ".webm", ".avi", ".mov", ".mkv"}
        if ext in video_exts:
            self._wallpaper.set_video(path)
        else:
            self._wallpaper.set_image(path)
        self._tray.showMessage(
            "PyQt Wallpaper Engine",
            f"壁纸已更新: {os.path.basename(path)}",
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )

    def _on_worker_error(self, msg: str) -> None:
        log.error("Worker error: %s", msg)
        self._status_bar.showMessage(f"Error: {msg}")
        self._tray.showMessage(
            "PyQt Wallpaper Engine", f"错误: {msg}",
            QSystemTrayIcon.MessageIcon.Warning, 5000
        )

    def _on_worker_finished(self) -> None:
        self._generate_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Show window on single/double click (mirrors on_activatedSysTrayIcon)."""
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show()

    def _on_exit(self) -> None:
        """Save config and quit (mirrors on_exitAppAction)."""
        self._stop_worker()
        self._save_config()
        QApplication.quit()

    # ------------------------------------------------------------------
    # Close event — quit the application when the window is closed
    # ------------------------------------------------------------------

    def closeEvent(self, event: QCloseEvent) -> None:
        self._on_exit()
        event.accept()

    # ------------------------------------------------------------------
    # Config persistence (mirrors config.json read/write in init() / on_exitAppAction)
    # ------------------------------------------------------------------

    def _load_config(self) -> None:
        if not os.path.isfile(_CONFIG_PATH):
            return
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            if "path" in cfg:
                self._path_edit.setText(cfg["path"])
            layout_idx = cfg.get("layout", 0)
            if 0 <= layout_idx < self._layout_combo.count():
                self._layout_combo.setCurrentIndex(layout_idx)
            self._interval_spin.setValue(cfg.get("interval", 0))
            self._width_spin.setValue(cfg.get("output_image_width", 1080))
            self._height_spin.setValue(cfg.get("output_image_height", 1920))
            self._positive_edit.setPlainText(cfg.get("positive_prompt", ""))
            self._negative_edit.setPlainText(cfg.get("negative_prompt", ""))
        except Exception as exc:
            log.warning("Could not load config: %s", exc)

    def _save_config(self) -> None:
        # Load existing config first so keys we don't manage
        # (e.g. output_image_path, output_video_path) are preserved.
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8") as fh:
                cfg = json.load(fh)
        except Exception:
            cfg = {}
        cfg.update({
            "path":                self._path_edit.text(),
            "layout":              self._layout_combo.currentIndex(),
            "interval":            self._interval_spin.value(),
            "output_image_width":  self._width_spin.value(),
            "output_image_height": self._height_spin.value(),
            "positive_prompt":     self._positive_edit.toPlainText(),
            "negative_prompt":     self._negative_edit.toPlainText(),
        })
        try:
            with open(_CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(cfg, fh, indent=2)
        except Exception as exc:
            log.warning("Could not save config: %s", exc)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _stop_worker(self) -> None:
        if self._worker and self._worker.isRunning():
            self._worker.stop()
            self._worker.wait(5000)
        self._worker = None
        self._generate_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
