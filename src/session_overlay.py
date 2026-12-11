"""Modal wait overlay so camera handshake and ROI apply never look frozen."""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QFrame, QLabel, QProgressBar, QVBoxLayout, QWidget

from ui_theme import theme_tokens


class SessionBusyOverlay(QWidget):
    """Full-parent dimmer with a flat native card, detail line, and progress bar."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("sessionBusyOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.hide()

        self._card = QFrame(self)
        self._card.setObjectName("formCard")
        self._card.setFixedWidth(420)
        inner = QVBoxLayout(self._card)
        inner.setContentsMargins(24, 20, 24, 20)
        inner.setSpacing(10)

        self._title = QLabel("Please wait")
        self._title.setObjectName("pageTitleMain")
        self._title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._title.setWordWrap(True)

        self._detail = QLabel("")
        self._detail.setObjectName("pageHint")
        self._detail.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self._detail.setWordWrap(True)

        self._bar = QProgressBar()
        self._bar.setFixedHeight(6)
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 0)  # indeterminate until determinate value is passed

        inner.addWidget(self._title)
        inner.addWidget(self._detail)
        inner.addSpacing(4)
        inner.addWidget(self._bar)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        layout.addWidget(self._card, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._tick)
        self.apply_theme()

    def apply_theme(self, theme: Optional[str] = None) -> None:
        c = theme_tokens(theme)
        self.setStyleSheet(
            f"QWidget#sessionBusyOverlay {{ background-color: {c['overlay_scrim']}; }}"
        )
        self._card.setStyleSheet(
            f"QFrame#formCard {{ background-color: {c['main']}; border: 1px solid {c['border']}; border-radius: 4px; }}"
        )
        self._bar.setStyleSheet(
            f"QProgressBar {{ border: none; background-color: {c['pane']}; border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background-color: {c['accent']}; border-radius: 3px; }}"
        )

    def show_message(
        self,
        title: str,
        detail: str = "",
        progress: Optional[int] = None,
        maximum: int = 100,
    ) -> None:
        self.apply_theme()
        self._title.setText(title)
        self._detail.setText(detail)
        self._detail.setVisible(bool(detail))
        if progress is None:
            self._bar.setRange(0, 0)
        else:
            self._bar.setRange(0, max(1, int(maximum)))
            self._bar.setValue(max(0, min(int(progress), max(1, int(maximum)))))
        if self.parent() is not None:
            self.setGeometry(self.parent().rect())
        self.raise_()
        self.show()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        if not self._timer.isActive():
            self._timer.start()

    def clear(self) -> None:
        self._timer.stop()
        self.hide()

    def keyPressEvent(self, event) -> None:
        event.accept()

    def _tick(self) -> None:
        if self.parent() is not None:
            self.setGeometry(self.parent().rect())
