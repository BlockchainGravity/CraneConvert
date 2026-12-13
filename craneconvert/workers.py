"""Run blocking work on a thread and get the result back on the GUI thread."""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, Signal

log = logging.getLogger(__name__)


class _Bridge(QObject):
    done = Signal(object, object, object)  # callback, result, error

    def __init__(self):
        super().__init__()
        self.done.connect(self._dispatch)

    @staticmethod
    def _dispatch(cb, res, err):
        try:
            cb(res, err)
        except Exception:
            log.exception("callback failed")


_bridge: _Bridge | None = None


def init() -> None:
    """Call once from the GUI thread before using run_in_thread."""
    global _bridge
    if _bridge is None:
        _bridge = _Bridge()


def run_in_thread(fn, cb) -> None:
    def work():
        try:
            res, err = fn(), None
        except BaseException as e:  # noqa: BLE001 - delivered to the callback
            res, err = None, e
        _bridge.done.emit(cb, res, err)

    threading.Thread(target=work, daemon=True).start()
