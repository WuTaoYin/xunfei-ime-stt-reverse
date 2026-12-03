import base64
import json
import struct
import threading
import time
import uuid

import websocket

from xunfei_asr import (
    ASRError,
    FRAME_BYTES,
    FRAME_SAMPLES,
    LANGUAGES,
    PAD_FRONT_MS,
    SAMPLE_RATE,
    XunfeiCloudASR,
    _elapsed_ms,
    _gmt_date,
    _websocket_url,
)


class OpusPCMStream:
    def __init__(self):
        try:
            import opuslib
        except ImportError as exc:
            raise ASRError(
                "未安装 opuslib，请安装 requirements.txt 中的依赖。"
            ) from exc

        try:
            self.encoder = opuslib.Encoder(SAMPLE_RATE, 1, "audio")
        except (OSError, RuntimeError) as exc:
            raise ASRError(
                "未找到 libopus 动态库，请安装或配置 libopus。"
            ) from exc
        self.pending = bytearray()

    def feed(self, pcm):
        if len(pcm) % 2:
            raise ASRError("PCM 音频必须按 16 位样本对齐。")
        self.pending.extend(pcm)
        frames = []
        while len(self.pending) >= FRAME_BYTES:
            raw_frame = bytes(self.pending[:FRAME_BYTES])
            del self.pending[:FRAME_BYTES]
            frames.append(self._encode_frame(raw_frame))
        return frames

    def flush(self):
        if not self.pending:
            return []
        frame = bytes(self.pending)
        frame += b"\x00" * (FRAME_BYTES - len(frame))
        self.pending.clear()
        return [self._encode_frame(frame)]

    def _encode_frame(self, pcm_frame):
        encoded = self.encoder.encode(pcm_frame, FRAME_SAMPLES)
        return struct.pack(">H", len(encoded)) + encoded


class XunfeiStreamingSession:
    def __init__(self, recognizer, language_id, on_event):
        if language_id not in LANGUAGES:
            raise ASRError("不支持所选识别语言。")
        self.recognizer = recognizer
        self.language_id = language_id
        self.on_event = on_event
        self.encoder = None
        self.connection = None
        self.receiver = None
        self.completed = threading.Event()
        self.send_lock = threading.Lock()
        self.transcript = ""
        self.message_count = 0
        self.audio_bytes = 0
        self.first_audio_at = None
        self.stop_at = None
        self.first_result_ms = None
        self.registration = {}
        self.provider_started = None
        self.connect_ms = None

    def start(self):
        if self.recognizer.credentials.missing_names():
            raise ASRError("服务端缺少讯飞凭据，请检查本地 .env 配置。")

        self.registration = self.recognizer.register_device()
        self.encoder = OpusPCMStream()
        language = LANGUAGES[self.language_id]
        host = (
            "iat-niche-api.xfyun.cn"
            if "language" in language
            else "100ime-iat-api.xfyun.cn"
        )
        device_id = base64.b64encode(uuid.uuid4().bytes).decode("ascii")[:22]
        business = {
            "aue": "opus-wb",
            "ent": language.get("engine", "sms16k"),
            "eos": 4000,
            "pd": "game",
            "vad_enable": True,
            "vad_speech_tail": 4000,
            "vad_timeout": 4000,
        }
        if "language" in language:
            business["language"] = language["language"]

        initial_pcm = bytes(
            SAMPLE_RATE * 2 * PAD_FRONT_MS // 1000
        )
        initial_frames = self.encoder.feed(initial_pcm)
        if not initial_frames:
            raise ASRError("无法创建讯飞识别初始化音频帧。")

        date = _gmt_date()
        self.provider_started = time.perf_counter()
        try:
            self.connection = websocket.create_connection(
                _websocket_url(self.recognizer.credentials, host, date),
                timeout=120,
                enable_multithread=True,
            )
        except (
            websocket.WebSocketException,
            OSError,
            TimeoutError,
        ) as exc:
            raise ASRError(
                "讯飞识别 WebSocket 连接失败。请检查网络与服务端配置。"
            ) from exc
        self.connect_ms = _elapsed_ms(self.provider_started)

        first = {
            "business": business,
            "common": {
                "app.ver": "3.0.1750",
                "app_id": self.recognizer.credentials.app_id,
                "device.imei": device_id,
                "device.imsi": device_id,
                "device_id": device_id,
                "uid": self.recognizer.uid,
            },
            "data": self._audio_payload(initial_frames[0], 1),
        }
        try:
            self.connection.send(json.dumps(first, separators=(",", ":")))
            for frame in initial_frames[1:]:
                self._send_audio_frame(frame)
        except (websocket.WebSocketException, OSError) as exc:
            self.close()
            raise ASRError("讯飞识别初始化帧发送失败。") from exc

        self.receiver = threading.Thread(
            target=self._receive_results,
            name="xunfei-result-reader",
            daemon=True,
        )
        self.receiver.start()
        return {
            **self.registration,
            "connect_ms": self.connect_ms,
        }

    def feed_pcm(self, pcm):
        if self.completed.is_set() or self.connection is None:
            raise ASRError("讯飞识别流已结束。")
        if self.audio_bytes + len(pcm) > SAMPLE_RATE * 2 * 180:
            raise ASRError("音频最长支持 180 秒。")
        if self.first_audio_at is None:
            self.first_audio_at = time.perf_counter()
        self.audio_bytes += len(pcm)
        try:
            for frame in self.encoder.feed(pcm):
                self._send_audio_frame(frame)
        except (websocket.WebSocketException, OSError) as exc:
            raise ASRError("向讯飞发送音频时连接中断。") from exc

    def finish(self):
        if self.connection is None or self.completed.is_set():
            return
        self.stop_at = time.perf_counter()
        try:
            for frame in self.encoder.flush():
                self._send_audio_frame(frame)
            self.connection.send(
                json.dumps(
                    {
                        "data": {
                            "audio": "",
                            "encoding": "opus-wb",
                            "format": "audio/L16;rate=16000",
                            "status": 2,
                        }
                    },
                    separators=(",", ":"),
                )
            )
        except (websocket.WebSocketException, OSError) as exc:
            raise ASRError("结束讯飞识别流时连接中断。") from exc

    def wait_for_result(self, timeout=60):
        if not self.completed.wait(timeout):
            self._emit(
                {
                    "type": "error",
                    "error": "等待讯飞最终识别结果超时。",
                }
            )
            self.completed.set()
        return self.transcript

    def close(self):
        connection = self.connection
        self.connection = None
        if connection is not None:
            try:
                connection.close()
            except websocket.WebSocketException:
                pass
        if (
            self.receiver
            and self.receiver is not threading.current_thread()
            and self.receiver.is_alive()
        ):
            self.receiver.join(timeout=1)

    def _send_audio_frame(self, frame):
        self.connection.send(
            json.dumps(
                {"data": self._audio_payload(frame, 1)},
                separators=(",", ":"),
            )
        )

    @staticmethod
    def _audio_payload(frame, status):
        return {
            "audio": base64.b64encode(frame).decode("ascii"),
            "encoding": "opus-wb",
            "format": "audio/L16;rate=16000",
            "status": status,
        }

    def _receive_results(self):
        try:
            while not self.completed.is_set():
                try:
                    raw_message = self.connection.recv()
                except websocket.WebSocketTimeoutException as exc:
                    raise ASRError("等待讯飞识别结果超时。") from exc
                if not raw_message:
                    raise ASRError("讯飞识别连接提前关闭。")
                try:
                    message = json.loads(raw_message)
                except (TypeError, ValueError) as exc:
                    raise ASRError("讯飞识别返回了无法解析的响应。") from exc
                if not isinstance(message, dict):
                    raise ASRError("讯飞识别返回了无法解析的响应。")

                self.message_count += 1
                code = message.get("code")
                if code not in (None, 0, "0"):
                    self.recognizer._clear_uid()
                    raise ASRError(
                        "讯飞识别失败，服务端 code 为 {}。".format(code)
                    )

                data = message.get("data") or {}
                result = data.get("result") or {}
                segments = result.get("ws") or []
                text = "".join(
                    candidate.get("w", "")
                    for segment in segments
                    for candidate in segment.get("cw", [])
                )
                if text:
                    if self.first_result_ms is None:
                        started = self.first_audio_at or self.provider_started
                        self.first_result_ms = _elapsed_ms(started)
                    self.transcript += text

                if data.get("status") in (2, "2"):
                    self._emit_final()
                    return
                if text:
                    self._emit(
                        {
                            "type": "partial",
                            "text": text,
                            "transcript": self.transcript,
                            "first_result_ms": self.first_result_ms,
                        }
                    )
        except ASRError as exc:
            self._emit({"type": "error", "error": str(exc)})
        except (websocket.WebSocketException, OSError, TimeoutError):
            self._emit({"type": "error", "error": "讯飞识别连接中断。"})
        except Exception:
            self._emit({"type": "error", "error": "讯飞识别响应处理失败。"})
        finally:
            self.completed.set()

    def _emit_final(self):
        started = self.first_audio_at or self.provider_started
        timings = {
            **self.registration,
            "connect_ms": self.connect_ms,
            "first_result_ms": self.first_result_ms,
            "provider_ms": _elapsed_ms(started),
            "stop_to_final_ms": (
                _elapsed_ms(self.stop_at)
                if self.stop_at is not None
                else None
            ),
            "audio_seconds": self.audio_bytes / (SAMPLE_RATE * 2),
            "message_count": self.message_count,
        }
        self._emit(
            {
                "type": "final",
                "text": self.transcript.strip(),
                "timings": timings,
            }
        )

    def _emit(self, event):
        try:
            self.on_event(event)
        except Exception:
            self.completed.set()
