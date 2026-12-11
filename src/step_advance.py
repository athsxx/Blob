"""Cancellable, pause-safe "advance to the next step after the PASS/FAIL announcement" controller.

One single-shot timer replaces the old per-decision ``QTimer.singleShot`` callbacks so that
Pause, Resume, Prev, Next, Stop and Start can never leave an inspection frozen on a decided
step or skip a step with a stale callback.
"""
from __future__ import annotations

from typing import Callable

from PyQt6.QtCore import QTimer


class StepAdvanceController:
    def __init__(
        self,
        delay_ms: int,
        advance: Callable[[], None],
        is_running: Callable[[], bool],
        is_paused: Callable[[], bool],
        resume_delay_ms: int = 300,
    ):
        self._delay_ms = int(delay_ms)
        self._resume_delay_ms = int(resume_delay_ms)
        self._advance = advance
        self._is_running = is_running
        self._is_paused = is_paused
        self.pending = False  # an advance is owed but was deferred by Pause
        self._timer = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fire)

    @property
    def active(self) -> bool:
        return self._timer.isActive()

    def schedule(self) -> None:
        """A step was decided: advance after the announcement delay (restarts any prior timer)."""
        self.pending = False
        self._timer.start(self._delay_ms)

    def cancel(self) -> None:
        """Prev / Next / Stop / Start: drop any queued advance so it cannot skip a step."""
        self._timer.stop()
        self.pending = False

    def on_pause(self) -> None:
        if self._timer.isActive():
            self._timer.stop()
            self.pending = True

    def on_resume(self, step_decided: bool = False) -> bool:
        """Return True when a deferred (or lost) advance was re-armed."""
        if self.pending or step_decided:
            self.pending = False
            self._timer.start(self._resume_delay_ms)
            return True
        return False

    def _fire(self) -> None:
        if not self._is_running():
            self.pending = False
            return
        if self._is_paused():
            self.pending = True
            return
        self.pending = False
        self._advance()
