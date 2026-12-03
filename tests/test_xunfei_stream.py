import json
import queue
import threading
import types
import unittest
from unittest.mock import patch

import websocket

from xunfei_asr import Credentials
from xunfei_stream import OpusPCMStream, XunfeiStreamingSession


class FakeOpusEncoder:
    def __init__(self, sample_rate, channels, application):
        self.sample_rate = sample_rate
        self.channels = channels
        self.application = application

    def encode(self, pcm, frame_samples):
        return b"opus"


class FakeWebSocket:
    def __init__(self):
        self.incoming = queue.Queue()
        self.sent = []
        self.closed = False

    def send(self, payload):
        self.sent.append(payload)
        frame = json.loads(payload)
        if frame.get("data", {}).get("status") == 2:
            self.incoming.put(
                json.dumps(
                    {
                        "code": 0,
                        "data": {
                            "result": {
                                "ws": [{"cw": [{"w": "流式测试"}]}]
                            },
                            "status": 2,
                        },
                    }
                )
            )

    def recv(self, timeout=None):
        try:
            return self.incoming.get(timeout=timeout)
        except queue.Empty as exc:
            raise websocket.WebSocketTimeoutException("test timeout") from exc

    def close(self):
        self.closed = True


class FakeRecognizer:
    def __init__(self):
        self.credentials = Credentials("demo-key", "demo-secret", "demo-app")
        self.uid = None
        self.registrations = 0
        self.cleared = False

    def register_device(self):
        self.registrations += 1
        self.uid = "123456789012345678"
        return {"registration_ms": 1.0, "uid_reused": False}

    def _clear_uid(self):
        self.uid = None
        self.cleared = True


class StreamingTests(unittest.TestCase):
    def setUp(self):
        self.opus_module = types.SimpleNamespace(Encoder=FakeOpusEncoder)
        self.opus_patch = patch.dict("sys.modules", {"opuslib": self.opus_module})
        self.opus_patch.start()
        self.addCleanup(self.opus_patch.stop)

    def test_pcm_stream_emits_complete_frames_and_flushes_tail(self):
        encoder = OpusPCMStream()

        self.assertEqual(encoder.feed(bytes(320)), [])
        frames = encoder.feed(bytes(320))
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][:2], b"\x00\x04")
        self.assertEqual(encoder.feed(bytes(320)), [])
        self.assertEqual(len(encoder.flush()), 1)

    def test_session_sends_live_frames_and_receives_final_result(self):
        fake_socket = FakeWebSocket()
        recognizer = FakeRecognizer()
        events = []
        session = XunfeiStreamingSession(
            recognizer,
            "mandarin",
            events.append,
        )

        with patch(
            "xunfei_stream.websocket.create_connection",
            return_value=fake_socket,
        ):
            session.start()
            session.feed_pcm(bytes(640))
            session.finish()
            text = session.wait_for_result(timeout=1)
            session.close()

        self.assertEqual(text, "流式测试")
        self.assertEqual(recognizer.registrations, 1)
        self.assertEqual(events[-1]["type"], "final")
        self.assertEqual(events[-1]["text"], "流式测试")
        self.assertGreaterEqual(len(fake_socket.sent), 12)
        self.assertTrue(fake_socket.closed)


if __name__ == "__main__":
    unittest.main()
