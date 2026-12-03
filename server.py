import importlib.util
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_DIR = Path(__file__).resolve().parent
LOCAL_VENDOR_DIR = PROJECT_DIR / ".state" / "vendor"
_DLL_DIRECTORY_HANDLES = []
if LOCAL_VENDOR_DIR.is_dir():
    sys.path.insert(0, str(LOCAL_VENDOR_DIR))
    os.environ["PATH"] = (
        str(LOCAL_VENDOR_DIR)
        + os.pathsep
        + os.environ.get("PATH", "")
    )
    if os.name == "nt":
        _DLL_DIRECTORY_HANDLES.append(
            os.add_dll_directory(str(LOCAL_VENDOR_DIR))
        )

from xunfei_asr import ASRError, Credentials, LANGUAGES, XunfeiCloudASR
from xunfei_stream import XunfeiStreamingSession


WEB_DIR = PROJECT_DIR / "web"
HOST = "127.0.0.1"
PORT = int(os.environ.get("STT_HTTP_PORT", "8789"))
STREAM_PORT = int(os.environ.get("STT_WS_PORT", str(PORT + 1)))
MAX_AUDIO_BYTES = 16000 * 2 * 180
ALLOWED_HOSTS = {
    "127.0.0.1:{}".format(PORT),
    "localhost:{}".format(PORT),
}
ALLOWED_ORIGINS = {
    "http://127.0.0.1:{}".format(PORT),
    "http://localhost:{}".format(PORT),
}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/audio-capture.js": ("audio-capture.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
}
STREAM_SERVER_READY = threading.Event()


def load_dotenv(path):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return

    for line in lines:
        value = line.strip()
        if not value or value.startswith("#"):
            continue
        if value.startswith("export "):
            value = value[7:].strip()
        name, separator, raw_value = value.partition("=")
        if not separator:
            continue
        name = name.strip()
        raw_value = raw_value.strip()
        if len(raw_value) >= 2 and raw_value[0] == raw_value[-1]:
            if raw_value[0] in ("'", '"'):
                raw_value = raw_value[1:-1]
        if name and name not in os.environ:
            os.environ[name] = raw_value


def dependency_status():
    missing = []
    for module_name, package_name in (
        ("requests", "requests"),
        ("websocket", "websocket-client"),
        ("opuslib", "opuslib"),
        ("websockets", "websockets"),
    ):
        if importlib.util.find_spec(module_name) is None:
            missing.append(package_name)
    return missing


def send_stream_event(connection, lock, event):
    with lock:
        try:
            connection.send(json.dumps(event, ensure_ascii=False))
        except Exception:
            pass


def handle_stream_connection(connection):
    send_lock = threading.Lock()
    session = None
    request = getattr(connection, "request", None)
    if request is not None and request.path != "/live":
        send_stream_event(
            connection, send_lock,
            {"type": "error", "error": "WebSocket 路径无效。"},
        )
        return

    try:
        first_message = connection.recv(timeout=15)
        if not isinstance(first_message, str):
            raise ASRError("请先发送流式识别配置。")
        try:
            start_message = json.loads(first_message)
        except ValueError as exc:
            raise ASRError("流式识别配置无法解析。") from exc
        if not isinstance(start_message, dict) or start_message.get("type") != "start":
            raise ASRError("请先发送流式识别配置。")

        language_id = start_message.get("language", "mandarin")
        if language_id not in LANGUAGES:
            raise ASRError("不支持所选识别语言。")
        credentials = Credentials.from_environment()
        if credentials.missing_names():
            raise ASRError("服务端缺少讯飞凭据，请检查本地 .env 配置。")
        missing_dependencies = dependency_status()
        if missing_dependencies:
            raise ASRError(
                "服务端依赖尚未安装：" + "、".join(missing_dependencies)
            )

        recognizer = XunfeiCloudASR(
            credentials, PROJECT_DIR / ".state" / "uid.txt"
        )
        session = XunfeiStreamingSession(
            recognizer,
            language_id,
            lambda event: send_stream_event(connection, send_lock, event),
        )
        timings = session.start()
        send_stream_event(
            connection,
            send_lock,
            {
                "type": "ready",
                "language": LANGUAGES[language_id]["label"],
                "timings": timings,
            },
        )
    except ASRError as exc:
        send_stream_event(
            connection, send_lock, {"type": "error", "error": str(exc)}
        )
        return
    except TimeoutError:
        send_stream_event(
            connection,
            send_lock,
            {"type": "error", "error": "等待流式识别配置超时。"},
        )
        return
    except Exception as exc:
        print("[STREAM START ERROR] {}".format(type(exc).__name__))
        send_stream_event(
            connection,
            send_lock,
            {"type": "error", "error": "无法启动讯飞识别流。"},
        )
        return

    try:
        for message in connection:
            if isinstance(message, bytes):
                session.feed_pcm(message)
                continue

            try:
                control = json.loads(message)
            except ValueError as exc:
                raise ASRError("流式识别控制消息无法解析。") from exc
            if isinstance(control, dict) and control.get("type") == "stop":
                session.finish()
                session.wait_for_result()
                break
            if isinstance(control, dict) and control.get("type") == "cancel":
                break
    except ASRError as exc:
        send_stream_event(
            connection, send_lock, {"type": "error", "error": str(exc)}
        )
    except Exception:
        pass
    finally:
        session.close()


def run_stream_server():
    from websockets.sync.server import serve

    with serve(
        handle_stream_connection,
        HOST,
        STREAM_PORT,
        origins=sorted(ALLOWED_ORIGINS),
        max_size=8192,
        compression=None,
    ) as server:
        STREAM_SERVER_READY.set()
        print(
            "讯飞流式 WebSocket：ws://{}:{}/live".format(HOST, STREAM_PORT)
        )
        server.serve_forever()


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "STTLatencyLab/1.0"

    def _is_local_request(self):
        if self.headers.get("Host", "").lower() not in ALLOWED_HOSTS:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in ALLOWED_ORIGINS

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self._security_headers()
        self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self' ws://127.0.0.1:{} ws://localhost:{}; "
            "media-src 'self'; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'".format(
                STREAM_PORT, STREAM_PORT
            ),
        )

    def do_GET(self):
        if not self._is_local_request():
            self._send_json(403, {"error": "仅允许本机页面访问。"})
            return

        path = urlsplit(self.path).path
        if path == "/api/status":
            credentials = Credentials.from_environment()
            missing_dependencies = dependency_status()
            self._send_json(
                200,
                {
                    "configured": not credentials.missing_names(),
                    "missing_credentials": credentials.missing_names(),
                    "missing_dependencies": missing_dependencies,
                    "stream_ready": STREAM_SERVER_READY.is_set(),
                    "languages": [
                        {
                            "id": language_id,
                            "label": value["label"],
                        }
                        for language_id, value in LANGUAGES.items()
                    ],
                },
            )
            return

        static_entry = STATIC_FILES.get(path)
        if static_entry is None:
            self._send_json(404, {"error": "页面不存在。"})
            return
        filename, content_type = static_entry
        content = (WEB_DIR / filename).read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self._security_headers()
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        started = time.perf_counter()
        if not self._is_local_request():
            self._send_json(403, {"error": "仅允许本机页面访问。"})
            return
        if urlsplit(self.path).path != "/api/recognize":
            self._send_json(404, {"error": "接口不存在。"})
            return

        if self.headers.get("Content-Type", "").split(";")[0].strip() != (
            "application/octet-stream"
        ):
            self._send_json(415, {"error": "请求必须包含 16 kHz PCM 音频。"})
            return
        if self.headers.get("X-Sample-Rate") != "16000":
            self._send_json(400, {"error": "音频采样率必须为 16000 Hz。"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "音频长度无效。"})
            return
        if content_length < 640:
            self._send_json(400, {"error": "录音太短，请录制至少 20 毫秒。"})
            return
        if content_length > MAX_AUDIO_BYTES:
            self._send_json(413, {"error": "音频最长支持 180 秒。"})
            return

        language_id = self.headers.get(
            "X-Recognition-Language", "mandarin"
        )
        if language_id not in LANGUAGES:
            self._send_json(400, {"error": "不支持所选识别语言。"})
            return

        pcm = self.rfile.read(content_length)
        if len(pcm) != content_length:
            self._send_json(400, {"error": "音频上传不完整。"})
            return

        credentials = Credentials.from_environment()
        missing_credentials = credentials.missing_names()
        if missing_credentials:
            self._send_json(
                503,
                {
                    "error": "服务端未配置讯飞凭据。",
                    "missing_credentials": missing_credentials,
                },
            )
            return
        missing_dependencies = dependency_status()
        if missing_dependencies:
            self._send_json(
                503,
                {
                    "error": "服务端依赖尚未安装。",
                    "missing_dependencies": missing_dependencies,
                },
            )
            return

        recognizer = XunfeiCloudASR(
            credentials, PROJECT_DIR / ".state" / "uid.txt"
        )
        try:
            transcript, timings = recognizer.recognize(pcm, language_id)
        except ASRError as exc:
            self._send_json(502, {"error": str(exc)})
            return
        except Exception as exc:
            print("[ASR ERROR] {}".format(type(exc).__name__))
            self._send_json(500, {"error": "识别失败。请检查服务端日志。"})
            return

        timings["request_ms"] = round(
            (time.perf_counter() - started) * 1000, 2
        )
        self._send_json(
            200,
            {
                "text": transcript,
                "language": LANGUAGES[language_id]["label"],
                "audio_seconds": round(content_length / (16000 * 2), 3),
                "timings": timings,
            },
        )

    def log_message(self, format_string, *args):
        message = format_string % args
        print("[{}] {}".format(self.log_date_time_string(), message))


def main():
    load_dotenv(PROJECT_DIR / ".env")
    stream_thread = threading.Thread(
        target=run_stream_server,
        name="xunfei-stream-server",
        daemon=True,
    )
    stream_thread.start()
    if not STREAM_SERVER_READY.wait(timeout=5):
        raise RuntimeError("本地 WebSocket 服务未能启动。")

    server = ThreadingHTTPServer((HOST, PORT), RequestHandler)
    print("讯飞 STT 延迟实验台：http://{}:{}".format(HOST, PORT))
    print("按 Ctrl+C 停止本地服务。")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在关闭本地服务。")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
