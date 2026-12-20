"""Sends X-Touch faders, meters, button LEDs and scribble strips."""

import logging
import threading
from collections.abc import Callable
from typing import Optional

from .x_touch_control import FeedbackState

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.05


class XTouchFeedback:
    def __init__(
        self,
        desired: Callable[[], FeedbackState],
        send_note: Callable[[int, int, int], bool],
        send_cc: Callable[[int, int, int], bool],
        send_sysex: Callable[[list[int]], bool],
        send_pitchwheel: Callable[[int, int], bool],
        send_aftertouch: Callable[[int, int], bool],
        connection_id: Callable[[], int],
        *,
        poll_seconds: float = POLL_SECONDS,
    ) -> None:
        self._desired = desired
        self._send_note = send_note
        self._send_cc = send_cc
        self._send_sysex = send_sysex
        self._send_pitchwheel = send_pitchwheel
        self._send_aftertouch = send_aftertouch
        self._connection_id = connection_id
        self._poll = poll_seconds
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._sent: FeedbackState = {}
        self._sent_connection = -1

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="x-touch-feedback", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def invalidate(self) -> None:
        with self._lock:
            self._sent = {}

    def update(self) -> None:
        connection = self._connection_id()
        with self._lock:
            if connection != self._sent_connection:
                self._sent = {}
            sent = dict(self._sent)
        for key, value in self._desired().items():
            kind, channel, number = key
            if kind != "aftertouch" and sent.get(key) == value:
                continue
            if kind == "note":
                delivered = self._send_note(channel, number, int(value))
            elif kind == "cc":
                delivered = self._send_cc(channel, number, int(value))
            elif kind == "pitch":
                delivered = self._send_pitchwheel(channel, int(value))
            elif kind == "aftertouch":
                delivered = self._send_aftertouch(channel, int(value))
            elif kind == "mcu-lcd":
                delivered = self._send_sysex(list(value))
            else:
                delivered = self._send_sysex(list(value))
            if not delivered:
                return
            sent[key] = value
        with self._lock:
            self._sent = sent
            self._sent_connection = connection

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.update()
            except Exception:
                logger.exception("Unexpected failure while updating X-Touch feedback")
            self._stop.wait(self._poll)
