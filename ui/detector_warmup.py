"""Prepare the face detector in the background after startup."""

import threading


_thread: threading.Thread | None = None
_start_lock = threading.Lock()
_finished = threading.Event()


def _warm_up() -> None:
    try:
        from core import detect

        detect.warm_up()
    except Exception:
        # Photo import reports detector errors when the user needs it.
        pass
    finally:
        _finished.set()


def start() -> None:
    global _thread
    with _start_lock:
        if _thread is not None:
            return
        thread = threading.Thread(target=_warm_up, daemon=True)
        thread.start()
        _thread = thread


def is_pending() -> bool:
    return _thread is not None and not _finished.is_set()
