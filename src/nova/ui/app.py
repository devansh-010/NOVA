"""Jarvis-inspired PySide6 Desktop Application UI for N.O.V.A."""

from collections.abc import Callable
from datetime import datetime
from enum import Enum
import html
import json
import math
import threading
from typing import Any
import urllib.request

from ..voice.stt import extract_wake_command

try:
    from PySide6.QtCore import (
        QEvent,
        QObject,
        QPointF,
        QRectF,
        QSize,
        Qt,
        QTimer,
        Signal,
    )
    from PySide6.QtGui import (
        QAction,
        QColor,
        QFont,
        QIcon,
        QPainter,
        QPen,
        QPixmap,
        QRadialGradient,
    )
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QFrame,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMainWindow,
        QMenu,
        QPushButton,
        QSystemTrayIcon,
        QTextEdit,
        QVBoxLayout,
        QWidget,
    )

    PYSIDE6_AVAILABLE = True
except ImportError:  # pragma: no cover - handled gracefully when PySide6 missing
    PYSIDE6_AVAILABLE = False


class NovaState(str, Enum):
    """Live operational states reflected by the animated Jarvis HUD orb."""

    IDLE = "Idle"
    LISTENING = "Listening"
    THINKING = "Thinking"
    SPEAKING = "Speaking"


def check_ollama_status(base_url: str, model: str, timeout: float = 2.0) -> tuple[bool, str]:
    """Check whether the local Ollama server is reachable and whether `model` is present."""
    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        models = [m.get("name", "") for m in payload.get("models", [])]
        if any(m == model or m.startswith(f"{model}:") for m in models):
            return True, f"Ollama: Online ({model})"
        return True, f"Ollama: Online ({model} not pulled)"
    except Exception:
        return False, f"Ollama: Offline ({model})"


class NovaUIController:
    """Toolkit-agnostic controller coordinating STT, NovaBrain, TTS, and UI callbacks."""

    def __init__(
        self,
        brain: Any,
        stt: Any,
        tts: Any,
        wake_word: str = "nova",
        verbal_reply: bool = True,
        on_state: Callable[[NovaState], None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
    ) -> None:
        self.brain = brain
        self.stt = stt
        self.tts = tts
        self.wake_word = wake_word
        self.verbal_reply = verbal_reply
        self.wake_word_enabled = False
        self.state = NovaState.IDLE
        self._on_state = on_state or (lambda _s: None)
        self._on_log = on_log or (lambda _role, _msg: None)
        self._lock = threading.Lock()

    def set_state(self, state: NovaState) -> None:
        """Update state and notify UI observer."""
        self.state = state
        self._on_state(state)

    def log(self, role: str, message: str) -> None:
        """Emit a formatted log event to the UI observer."""
        self._on_log(role, message)

    def _run_brain_and_speak(self, command: str, speak_response: bool) -> str:
        """Execute a command through NovaBrain, log tool calls, and optionally speak."""
        self.set_state(NovaState.THINKING)

        def _handle_tool(name: str, args: dict[str, Any], result: str) -> None:
            arg_str = ", ".join(f"{k}={v!r}" for k, v in args.items())
            self.log("TOOL", f"{name}({arg_str}) -> {result}")

        try:
            response = self.brain.handle_command(command, on_tool_call=_handle_tool)
        except TypeError:
            response = self.brain.handle_command(command)

        self.log("NOVA", response)
        if speak_response and self.verbal_reply and self.tts is not None:
            self.set_state(NovaState.SPEAKING)
            try:
                self.tts.speak(response)
            except Exception as exc:
                self.log("SYSTEM", f"TTS playback error: {exc}")
        return response

    def process_text_command(self, text: str) -> str:
        """Handle a typed text command from the input bar."""
        cleaned = text.strip()
        if not cleaned:
            return ""
        with self._lock:
            self.log("YOU", cleaned)
            try:
                return self._run_brain_and_speak(cleaned, speak_response=self.verbal_reply)
            finally:
                self.set_state(NovaState.IDLE)

    def process_voice_turn(self, require_wake_word: bool = False) -> str:
        """Record one voice utterance, transcribe, execute, and speak reply."""
        with self._lock:
            if not self.stt.has_microphone():
                self.log("SYSTEM", "No microphone detected.")
                self.set_state(NovaState.IDLE)
                return ""

            self.set_state(NovaState.LISTENING)
            try:
                transcript = self.stt.listen()
            except Exception as exc:
                self.log("SYSTEM", f"Microphone/STT error: {exc}")
                self.set_state(NovaState.IDLE)
                return ""

            if not transcript:
                if not require_wake_word:
                    self.log("SYSTEM", "No speech detected.")
                self.set_state(NovaState.IDLE)
                return ""

            command = transcript
            if require_wake_word:
                extracted = extract_wake_command(transcript, self.wake_word)
                if extracted is None:
                    self.set_state(NovaState.IDLE)
                    return ""
                self.log("VOICE", transcript)
                command = extracted
            else:
                self.log("VOICE", transcript)

            try:
                return self._run_brain_and_speak(command, speak_response=True)
            finally:
                self.set_state(NovaState.IDLE)


if PYSIDE6_AVAILABLE:

    class _UIBridge(QObject):
        """Qt signal bridge marshalling background worker updates onto the GUI thread."""

        state_changed = Signal(object)
        log_added = Signal(str, str)
        status_updated = Signal(bool, str, bool)
        busy_changed = Signal(bool)

    class JarvisOrbWidget(QWidget):
        """Custom-painted sci-fi Jarvis status orb reflecting NOVA's live state."""

        _PALETTES = {
            NovaState.IDLE: (QColor("#00D4FF"), QColor("#0E4D92"), 1.0),
            NovaState.LISTENING: (QColor("#00FFC6"), QColor("#00B4D8"), 2.4),
            NovaState.THINKING: (QColor("#FFB703"), QColor("#3A86FF"), 4.2),
            NovaState.SPEAKING: (QColor("#7B61FF"), QColor("#00E5FF"), 3.0),
        }

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self._state = NovaState.IDLE
            self._phase = 0.0
            self.setMinimumSize(170, 170)
            self.setMaximumHeight(190)

            self._timer = QTimer(self)
            self._timer.timeout.connect(self._advance_animation)
            self._timer.start(30)

        def set_state(self, state: NovaState) -> None:
            self._state = state
            self.update()

        def _advance_animation(self) -> None:
            _, _, speed = self._PALETTES[self._state]
            self._phase = (self._phase + 0.03 * speed) % (2 * math.pi * 100)
            self.update()

        def paintEvent(self, _event: Any) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)

            primary, secondary, speed = self._PALETTES[self._state]
            cx = self.width() / 2.0
            cy = self.height() / 2.0
            base_r = min(self.width(), self.height()) * 0.37
            pulse = 1.0 + 0.06 * math.sin(self._phase * 2.0)

            # Outer radial glow
            glow = QRadialGradient(QPointF(cx, cy), base_r * 1.45 * pulse)
            glow_color = QColor(primary)
            glow_color.setAlpha(95)
            glow.setColorAt(0.25, glow_color)
            glow.setColorAt(1.0, QColor(7, 11, 20, 0))
            painter.setBrush(glow)
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(QPointF(cx, cy), base_r * 1.45 * pulse, base_r * 1.45 * pulse)

            # Outer rotating segmented arcs
            outer_rect = QRectF(cx - base_r, cy - base_r, base_r * 2, base_r * 2)
            pen_outer = QPen(primary, 3.0)
            pen_outer.setCapStyle(Qt.RoundCap)
            painter.setPen(pen_outer)
            angle_deg = math.degrees(self._phase) * (1.2 if speed > 1 else 0.6)
            for offset in (0, 120, 240):
                painter.drawArc(outer_rect, int((angle_deg + offset) * 16), 70 * 16)

            # Inner counter-rotating ring
            inner_r = base_r * 0.74
            inner_rect = QRectF(cx - inner_r, cy - inner_r, inner_r * 2, inner_r * 2)
            pen_inner = QPen(secondary, 2.2)
            pen_inner.setCapStyle(Qt.RoundCap)
            painter.setPen(pen_inner)
            for offset in (45, 225):
                painter.drawArc(inner_rect, int((-angle_deg * 1.5 + offset) * 16), 110 * 16)

            # Core circle + state label
            core_r = base_r * 0.48 * (1.0 + 0.04 * math.sin(self._phase * 3.0))
            core_fill = QColor(primary)
            core_fill.setAlpha(45)
            painter.setBrush(core_fill)
            painter.setPen(QPen(primary, 1.8))
            painter.drawEllipse(QPointF(cx, cy), core_r, core_r)

            painter.setPen(QColor("#E6F7FF"))
            font = QFont("Segoe UI", 9, QFont.Bold)
            painter.setFont(font)
            painter.drawText(
                QRectF(cx - core_r, cy - 12, core_r * 2, 24),
                Qt.AlignCenter,
                self._state.value.upper(),
            )

    def _create_tray_icon() -> QIcon:
        """Render a crisp cyan-blue glowing N.O.V.A. tray icon dynamically."""
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor("#081020"))
        painter.setPen(QPen(QColor("#00E5FF"), 4))
        painter.drawEllipse(4, 4, 56, 56)
        painter.setPen(QColor("#00E5FF"))
        painter.setFont(QFont("Segoe UI", 26, QFont.Bold))
        painter.drawText(QRectF(0, 0, 64, 64), Qt.AlignCenter, "N")
        painter.end()
        return QIcon(pixmap)

    class _MiniStatusDot(QWidget):
        """Compact glowing indicator dot for the floating mini pill HUD."""

        _COLORS = {
            NovaState.IDLE: QColor("#00D4FF"),
            NovaState.LISTENING: QColor("#00FFC6"),
            NovaState.THINKING: QColor("#FFB703"),
            NovaState.SPEAKING: QColor("#7B61FF"),
        }

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self._state = NovaState.IDLE
            self.setFixedSize(16, 16)

        def set_state(self, state: NovaState) -> None:
            self._state = state
            self.update()

        def paintEvent(self, _event: Any) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.Antialiasing)
            color = self._COLORS[self._state]
            glow = QColor(color)
            glow.setAlpha(95)
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(1, 1, 14, 14)
            painter.setBrush(color)
            painter.drawEllipse(4, 4, 8, 8)

    class NovaMiniOverlay(QWidget):
        """Top-center frameless always-on-top mini pill HUD."""

        talk_requested = Signal()
        restore_requested = Signal()

        _STATE_LABELS = {
            NovaState.IDLE: "Idle",
            NovaState.LISTENING: "Listening...",
            NovaState.THINKING: "Thinking...",
            NovaState.SPEAKING: "Speaking...",
        }

        def __init__(self, parent: QWidget | None = None) -> None:
            super().__init__(parent)
            self.setWindowFlags(
                Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
            )
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setFixedSize(460, 48)
            self._state = NovaState.IDLE

            outer = QHBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)

            pill = QFrame(self)
            pill.setObjectName("miniPill")
            pill.setStyleSheet(
                """
                QFrame#miniPill {
                    background-color: rgba(8, 16, 30, 238);
                    border: 1px solid #00D4FF;
                    border-radius: 22px;
                }
                QLabel#miniState {
                    color: #00E5FF;
                    font-family: "Segoe UI";
                    font-size: 11px;
                    font-weight: 700;
                }
                QLabel#miniActivity {
                    color: #DCEEFF;
                    font-family: "Segoe UI";
                    font-size: 11px;
                }
                QPushButton {
                    background-color: #0E2A47;
                    border: 1px solid #1E6A9E;
                    border-radius: 13px;
                    padding: 4px 11px;
                    color: #E6F7FF;
                    font-size: 11px;
                    font-weight: 600;
                }
                QPushButton:hover {
                    background-color: #15406B;
                    border-color: #00E5FF;
                }
                QPushButton:disabled {
                    color: #5E7B96;
                    border-color: #15314B;
                }
                """
            )
            pill_layout = QHBoxLayout(pill)
            pill_layout.setContentsMargins(14, 6, 10, 6)
            pill_layout.setSpacing(8)

            self.status_dot = _MiniStatusDot(pill)
            self.state_label = QLabel("Idle", pill)
            self.state_label.setObjectName("miniState")
            self.state_label.setMinimumWidth(68)

            self.activity_label = QLabel("NOVA standing by", pill)
            self.activity_label.setObjectName("miniActivity")

            self.talk_btn = QPushButton("Talk", pill)
            self.talk_btn.setFixedHeight(26)
            self.talk_btn.clicked.connect(self.talk_requested.emit)

            self.restore_btn = QPushButton("HUD", pill)
            self.restore_btn.setFixedHeight(26)
            self.restore_btn.setToolTip("Restore full NOVA HUD")
            self.restore_btn.clicked.connect(self.restore_requested.emit)

            pill_layout.addWidget(self.status_dot)
            pill_layout.addWidget(self.state_label)
            pill_layout.addWidget(self.activity_label, stretch=1)
            pill_layout.addWidget(self.talk_btn)
            pill_layout.addWidget(self.restore_btn)
            outer.addWidget(pill)

            self.reposition_top_center()

        def reposition_top_center(self) -> None:
            """Position the floating pill at the top-center of the primary screen."""
            screen = QApplication.primaryScreen()
            if screen is None:
                return
            geom = screen.availableGeometry()
            x = geom.x() + (geom.width() - self.width()) // 2
            y = geom.y() + 12
            self.move(x, y)

        def set_state(self, state: NovaState) -> None:
            """Update the mini orb color and state text."""
            self._state = state
            self.status_dot.set_state(state)
            self.state_label.setText(self._STATE_LABELS.get(state, state.value))

        def set_activity(self, text: str) -> None:
            """Display a compact single-line summary of recent speech or tool activity."""
            cleaned = " ".join(text.split())
            if len(cleaned) > 42:
                cleaned = f"{cleaned[:39]}..."
            self.activity_label.setText(cleaned)

        def set_busy(self, busy: bool) -> None:
            """Disable quick Talk while a command is actively running."""
            self.talk_btn.setEnabled(not busy)

        def mouseDoubleClickEvent(self, event: Any) -> None:
            self.restore_requested.emit()
            super().mouseDoubleClickEvent(event)

    class NovaMainWindow(QMainWindow):
        """Main Jarvis HUD window for N.O.V.A."""

        def __init__(
            self,
            brain: Any,
            stt: Any,
            tts: Any,
            android: Any,
            model_name: str,
            base_url: str,
            wake_word: str = "nova",
        ) -> None:
            super().__init__()
            self.android = android
            self.model_name = model_name
            self.base_url = base_url
            self._quitting = False
            self._tray_notified = False
            self._wake_stop_event = threading.Event()
            self._wake_thread: threading.Thread | None = None

            self._bridge = _UIBridge()
            self._bridge.state_changed.connect(self._on_state_changed)
            self._bridge.log_added.connect(self._append_log)
            self._bridge.status_updated.connect(self._apply_status_labels)
            self._bridge.busy_changed.connect(self._set_busy)

            self.controller = NovaUIController(
                brain=brain,
                stt=stt,
                tts=tts,
                wake_word=wake_word,
                verbal_reply=True,
                on_state=lambda s: self._bridge.state_changed.emit(s),
                on_log=lambda r, m: self._bridge.log_added.emit(r, m),
            )

            self._build_ui(wake_word)
            self._setup_mini_overlay()
            self._setup_tray()
            self._refresh_status_async()

            self._status_timer = QTimer(self)
            self._status_timer.timeout.connect(self._refresh_status_async)
            self._status_timer.start(15000)

            self._append_log("SYSTEM", "N.O.V.A. HUD online. Click Talk or type a command.")

        def _build_ui(self, wake_word: str) -> None:
            self.setWindowTitle("N.O.V.A. — Neural Omnichannel Virtual Agent")
            self.resize(840, 660)
            self.setMinimumSize(680, 540)
            self.setWindowIcon(_create_tray_icon())

            self.setStyleSheet(
                """
                QMainWindow, QWidget#root {
                    background-color: #070B14;
                    color: #DCEEFF;
                    font-family: "Segoe UI";
                }
                QFrame#card {
                    background-color: #0D1526;
                    border: 1px solid #163252;
                    border-radius: 12px;
                }
                QLabel#title {
                    color: #00E5FF;
                    font-size: 18px;
                    font-weight: 700;
                    letter-spacing: 2px;
                }
                QLabel#subtitle {
                    color: #7FA7C7;
                    font-size: 11px;
                }
                QLabel#badge {
                    background-color: #0B1B30;
                    border: 1px solid #1A436B;
                    border-radius: 8px;
                    padding: 4px 10px;
                    font-size: 11px;
                    color: #9BD8FF;
                }
                QTextEdit#logView {
                    background-color: #09101E;
                    border: 1px solid #152D4A;
                    border-radius: 10px;
                    padding: 10px;
                    color: #E2F1FF;
                    font-family: "Consolas", "Cascadia Code", monospace;
                    font-size: 12px;
                }
                QLineEdit#cmdInput {
                    background-color: #09101E;
                    border: 1px solid #1E4A75;
                    border-radius: 8px;
                    padding: 10px 12px;
                    color: #FFFFFF;
                    font-size: 13px;
                }
                QLineEdit#cmdInput:focus {
                    border: 1px solid #00E5FF;
                }
                QPushButton {
                    background-color: #10253F;
                    border: 1px solid #1E578A;
                    border-radius: 8px;
                    padding: 9px 16px;
                    color: #D8F3FF;
                    font-weight: 600;
                }
                QPushButton:hover {
                    background-color: #163457;
                    border-color: #00E5FF;
                }
                QPushButton:disabled {
                    background-color: #0B1524;
                    color: #557089;
                    border-color: #12263C;
                }
                QPushButton#talkBtn {
                    background-color: #005F8C;
                    border: 1px solid #00E5FF;
                    color: #FFFFFF;
                    font-size: 13px;
                    padding: 10px 24px;
                }
                QPushButton#talkBtn:hover {
                    background-color: #0077B6;
                }
                QCheckBox {
                    color: #AEE4FF;
                    spacing: 8px;
                    font-size: 12px;
                }
                QCheckBox::indicator {
                    width: 16px;
                    height: 16px;
                    border-radius: 4px;
                    border: 1px solid #1E578A;
                    background-color: #09101E;
                }
                QCheckBox::indicator:checked {
                    background-color: #00B4D8;
                    border-color: #00E5FF;
                }
                """
            )

            root = QWidget(self)
            root.setObjectName("root")
            self.setCentralWidget(root)
            layout = QVBoxLayout(root)
            layout.setContentsMargins(16, 16, 16, 16)
            layout.setSpacing(12)

            # Header card
            header = QFrame()
            header.setObjectName("card")
            header_layout = QHBoxLayout(header)
            header_layout.setContentsMargins(16, 12, 16, 12)

            title_box = QVBoxLayout()
            title_lbl = QLabel("N.O.V.A.")
            title_lbl.setObjectName("title")
            sub_lbl = QLabel("Neural Omnichannel Virtual Agent")
            sub_lbl.setObjectName("subtitle")
            title_box.addWidget(title_lbl)
            title_box.addWidget(sub_lbl)
            header_layout.addLayout(title_box)
            header_layout.addStretch(1)

            self.ollama_badge = QLabel(f"Ollama: Checking ({self.model_name})")
            self.ollama_badge.setObjectName("badge")
            self.adb_badge = QLabel("Android ADB: Checking...")
            self.adb_badge.setObjectName("badge")
            header_layout.addWidget(self.ollama_badge)
            header_layout.addWidget(self.adb_badge)
            layout.addWidget(header)

            # Orb + Controls card
            hud_card = QFrame()
            hud_card.setObjectName("card")
            hud_layout = QVBoxLayout(hud_card)
            hud_layout.setContentsMargins(14, 10, 14, 14)
            hud_layout.setSpacing(10)

            self.orb = JarvisOrbWidget()
            hud_layout.addWidget(self.orb)

            controls_row = QHBoxLayout()
            controls_row.setSpacing(14)

            self.talk_btn = QPushButton("Talk")
            self.talk_btn.setObjectName("talkBtn")
            self.talk_btn.setMinimumSize(QSize(130, 40))
            self.talk_btn.clicked.connect(self._on_talk_clicked)

            self.wake_toggle = QCheckBox(f'Wake Word ("{wake_word}")')
            self.wake_toggle.toggled.connect(self._on_wake_toggled)

            self.verbal_toggle = QCheckBox("Verbal Replies")
            self.verbal_toggle.setChecked(True)
            self.verbal_toggle.toggled.connect(self._on_verbal_toggled)

            self.mini_btn = QPushButton("Mini Pill")
            self.mini_btn.setToolTip("Minimize to top-center floating pill HUD")
            self.mini_btn.clicked.connect(self._minimize_to_mini_hud)

            controls_row.addStretch(1)
            controls_row.addWidget(self.talk_btn)
            controls_row.addWidget(self.wake_toggle)
            controls_row.addWidget(self.verbal_toggle)
            controls_row.addWidget(self.mini_btn)
            controls_row.addStretch(1)
            hud_layout.addLayout(controls_row)
            layout.addWidget(hud_card)

            # Conversation & Tool Log
            self.log_view = QTextEdit()
            self.log_view.setObjectName("logView")
            self.log_view.setReadOnly(True)
            layout.addWidget(self.log_view, stretch=1)

            # Text Input Row
            input_row = QHBoxLayout()
            input_row.setSpacing(10)
            self.cmd_input = QLineEdit()
            self.cmd_input.setObjectName("cmdInput")
            self.cmd_input.setPlaceholderText("Type a command for NOVA (e.g. 'Open chrome', 'Search the web for...')")
            self.cmd_input.returnPressed.connect(self._on_send_clicked)

            self.send_btn = QPushButton("Send")
            self.send_btn.setMinimumHeight(40)
            self.send_btn.clicked.connect(self._on_send_clicked)

            input_row.addWidget(self.cmd_input, stretch=1)
            input_row.addWidget(self.send_btn)
            layout.addLayout(input_row)

        def _setup_mini_overlay(self) -> None:
            self.mini_overlay = NovaMiniOverlay()
            self.mini_overlay.talk_requested.connect(self._on_talk_clicked)
            self.mini_overlay.restore_requested.connect(self._restore_from_tray)

        def _show_mini_overlay(self) -> None:
            self.mini_overlay.reposition_top_center()
            self.mini_overlay.show()
            self.mini_overlay.raise_()

        def _minimize_to_mini_hud(self) -> None:
            self.showMinimized()
            self._show_mini_overlay()

        def _setup_tray(self) -> None:
            self.tray_icon: QSystemTrayIcon | None = None
            if not QSystemTrayIcon.isSystemTrayAvailable():
                return

            tray = QSystemTrayIcon(_create_tray_icon(), self)
            tray.setToolTip("N.O.V.A. — Local AI Assistant")
            menu = QMenu(self)

            show_action = QAction("Show NOVA", self)
            show_action.triggered.connect(self._restore_from_tray)
            talk_action = QAction("Talk Now", self)
            talk_action.triggered.connect(self._on_talk_clicked)
            quit_action = QAction("Quit", self)
            quit_action.triggered.connect(self._quit_app)

            menu.addAction(show_action)
            menu.addAction(talk_action)
            menu.addSeparator()
            menu.addAction(quit_action)

            tray.setContextMenu(menu)
            tray.activated.connect(self._on_tray_activated)
            tray.show()
            self.tray_icon = tray

        def _restore_from_tray(self) -> None:
            self.mini_overlay.hide()
            self.showNormal()
            self.raise_()
            self.activateWindow()

        def changeEvent(self, event: Any) -> None:
            if event.type() == QEvent.Type.WindowStateChange:
                if self.isMinimized():
                    self._show_mini_overlay()
                elif self.isVisible():
                    self.mini_overlay.hide()
            super().changeEvent(event)

        def _on_tray_activated(self, reason: Any) -> None:
            if reason in (
                QSystemTrayIcon.ActivationReason.Trigger,
                QSystemTrayIcon.ActivationReason.DoubleClick,
            ):
                self._restore_from_tray()

        def _quit_app(self) -> None:
            self._quitting = True
            self._wake_stop_event.set()
            if self.controller.tts is not None:
                try:
                    self.controller.tts.stop()
                except Exception:
                    pass
            if self.tray_icon is not None:
                self.tray_icon.hide()
            self.mini_overlay.close()
            QApplication.quit()

        def closeEvent(self, event: Any) -> None:
            if not self._quitting and self.tray_icon is not None and self.tray_icon.isVisible():
                event.ignore()
                self.hide()
                self._show_mini_overlay()
                if not self._tray_notified:
                    self._tray_notified = True
                    self.tray_icon.showMessage(
                        "N.O.V.A.",
                        "Running in the system tray. Click the icon or mini pill to reopen.",
                        QSystemTrayIcon.MessageIcon.Information,
                        2500,
                    )
                return
            self._wake_stop_event.set()
            self.mini_overlay.close()
            super().closeEvent(event)

        def _on_state_changed(self, state: NovaState) -> None:
            self.orb.set_state(state)
            self.mini_overlay.set_state(state)

        def _set_busy(self, busy: bool) -> None:
            self.talk_btn.setEnabled(not busy)
            self.send_btn.setEnabled(not busy)
            self.mini_overlay.set_busy(busy)

        def _append_log(self, role: str, message: str) -> None:
            if role in ("VOICE", "YOU"):
                self.mini_overlay.set_activity(f'Heard: "{message}"')
            elif role == "TOOL":
                tool_name = message.split("(", 1)[0].strip()
                self.mini_overlay.set_activity(f"Tool: {tool_name}")
            elif role == "NOVA":
                self.mini_overlay.set_activity(f"NOVA: {message}")
            else:
                self.mini_overlay.set_activity(message)
            colors = {
                "YOU": "#7CE8FF",
                "VOICE": "#52FFB8",
                "TOOL": "#FFC857",
                "NOVA": "#E2F1FF",
                "SYSTEM": "#8BA6C1",
            }
            color = colors.get(role, "#DCEEFF")
            ts = datetime.now().strftime("%H:%M:%S")
            safe_msg = html.escape(message).replace("\n", "<br>")
            self.log_view.append(
                f'<span style="color:#4D6B88;">[{ts}]</span> '
                f'<b style="color:{color};">[{html.escape(role)}]</b> '
                f'<span style="color:{color};">{safe_msg}</span>'
            )

        def _apply_status_labels(self, ollama_ok: bool, ollama_text: str, adb_ok: bool) -> None:
            o_color = "#52FFB8" if ollama_ok else "#FF6B6B"
            a_color = "#52FFB8" if adb_ok else "#FFC857"
            self.ollama_badge.setText(ollama_text)
            self.ollama_badge.setStyleSheet(
                f"background-color:#0B1B30; border:1px solid {o_color}; "
                f"border-radius:8px; padding:4px 10px; font-size:11px; color:{o_color};"
            )
            adb_text = "Android ADB: Connected" if adb_ok else "Android ADB: Disconnected"
            self.adb_badge.setText(adb_text)
            self.adb_badge.setStyleSheet(
                f"background-color:#0B1B30; border:1px solid {a_color}; "
                f"border-radius:8px; padding:4px 10px; font-size:11px; color:{a_color};"
            )

        def _refresh_status_async(self) -> None:
            def _probe() -> None:
                ollama_ok, ollama_text = check_ollama_status(self.base_url, self.model_name)
                try:
                    adb_ok = bool(self.android.is_connected())
                except Exception:
                    adb_ok = False
                self._bridge.status_updated.emit(ollama_ok, ollama_text, adb_ok)

            threading.Thread(target=_probe, daemon=True).start()

        def _on_verbal_toggled(self, checked: bool) -> None:
            self.controller.verbal_reply = checked
            state = "enabled" if checked else "muted"
            self._append_log("SYSTEM", f"Verbal replies {state}.")

        def _on_send_clicked(self) -> None:
            text = self.cmd_input.text().strip()
            if not text:
                return
            self.cmd_input.clear()

            def _worker() -> None:
                self._bridge.busy_changed.emit(True)
                try:
                    self.controller.process_text_command(text)
                finally:
                    self._bridge.busy_changed.emit(False)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_talk_clicked(self) -> None:
            def _worker() -> None:
                self._bridge.busy_changed.emit(True)
                try:
                    self.controller.process_voice_turn(require_wake_word=False)
                finally:
                    self._bridge.busy_changed.emit(False)

            threading.Thread(target=_worker, daemon=True).start()

        def _on_wake_toggled(self, checked: bool) -> None:
            self.controller.wake_word_enabled = checked
            if checked:
                self._wake_stop_event.clear()
                self._append_log(
                    "SYSTEM", f'Wake-word listening enabled (say "{self.controller.wake_word}...").'
                )
                if self._wake_thread is None or not self._wake_thread.is_alive():
                    self._wake_thread = threading.Thread(
                        target=self._wake_word_loop, daemon=True
                    )
                    self._wake_thread.start()
            else:
                self._wake_stop_event.set()
                self._append_log("SYSTEM", "Wake-word listening disabled.")

        def _wake_word_loop(self) -> None:
            while not self._wake_stop_event.is_set() and self.controller.wake_word_enabled:
                self.controller.process_voice_turn(require_wake_word=True)


def run_ui_app(
    brain: Any,
    stt: Any,
    tts: Any,
    android: Any,
    model_name: str,
    base_url: str,
    wake_word: str = "nova",
) -> int:
    """Launch the PySide6 Jarvis desktop window."""
    if not PYSIDE6_AVAILABLE:
        raise RuntimeError(
            "PySide6 is not installed in this environment. "
            "Install it with 'pip install PySide6' to run --ui."
        )

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    window = NovaMainWindow(
        brain=brain,
        stt=stt,
        tts=tts,
        android=android,
        model_name=model_name,
        base_url=base_url,
        wake_word=wake_word,
    )
    window.show()
    return int(app.exec())
