"""Deterministic timing tests; does not require WGC or a GPU."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch, Mock
import threading
from windows_capture import Capture, wait_until


class VideoPacingTests(TestCase):
    def test_60fps_with_8ms_encoder(self):
        clock = [0.0]
        sent = []
        def sleep(seconds):
            clock[0] += seconds
        def publish(kind, timestamp, payload):
            sent.append(clock[0])
            if len(sent) == 120:
                capture.stop_event.set()
        def encode(frame, force):
            clock[0] += 0.008
            return [(1 if force else 0, len(sent), b"frame")]
        with patch("windows_capture.time.monotonic", side_effect=lambda: clock[0]), \
             patch("windows_capture.time.sleep", side_effect=sleep):
            capture = Capture(SimpleNamespace(size=(1280, 720)), 60, 4000, "nvenc",
                              publish, threading.Event())
            capture.encoder = SimpleNamespace(encode=encode)
            capture.verify_target = Mock()
            capture._encode()
            self.assertIsNone(capture.error)
            self.assertEqual(len(sent), 120)
            self.assertAlmostEqual(sent[-1]-sent[0], 119/60, places=6)
            source_fps, encoded_fps, encode_ms = capture.telemetry()
            self.assertEqual(source_fps, 0)
            self.assertGreater(encoded_fps, 59)
            self.assertAlmostEqual(encode_ms, 8, places=6)

    def test_wait_already_stopped(self):
        event = threading.Event()
        event.set()
        with patch("windows_capture.time.sleep") as sleep:
            wait_until(float("inf"), event)
            sleep.assert_not_called()
