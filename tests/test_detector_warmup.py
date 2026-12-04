import importlib
import threading
import unittest
from unittest.mock import patch

from ui import detector_warmup


class DetectorWarmupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(importlib.reload, detector_warmup)

    def join_worker(self) -> None:
        thread = detector_warmup._thread
        assert thread is not None
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())

    def test_not_pending_before_start(self) -> None:
        self.assertFalse(detector_warmup.is_pending())

    def test_pending_until_warmup_finishes(self) -> None:
        entered = threading.Event()
        release = threading.Event()

        def block_warmup() -> None:
            entered.set()
            release.wait()

        with patch("core.detect.warm_up", side_effect=block_warmup):
            detector_warmup.start()
            try:
                self.assertTrue(entered.wait(timeout=5))
                self.assertTrue(detector_warmup.is_pending())
            finally:
                release.set()
                self.join_worker()

        self.assertFalse(detector_warmup.is_pending())

    def test_missing_model_ends_warmup_without_thread_exception(self) -> None:
        with (
            patch("core.detect.warm_up", side_effect=FileNotFoundError),
            patch.object(threading, "excepthook") as excepthook,
        ):
            detector_warmup.start()
            self.join_worker()

        excepthook.assert_not_called()
        self.assertFalse(detector_warmup.is_pending())

    def test_start_only_runs_warmup_once(self) -> None:
        with patch("core.detect.warm_up") as warm_up:
            detector_warmup.start()
            detector_warmup.start()
            self.join_worker()

        warm_up.assert_called_once_with()
