import argparse
import json
import threading
import time
import wave
from urllib.parse import urlsplit

from websockets.sync.client import connect


def read_pcm(path):
    with wave.open(path, "rb") as audio:
        if (
            audio.getnchannels() != 1
            or audio.getsampwidth() != 2
            or audio.getframerate() != 16000
        ):
            raise ValueError("输入音频必须为 16 kHz 单声道 16-bit PCM WAV。")
        return audio.readframes(audio.getnframes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("audio", help="16 kHz mono 16-bit PCM WAV")
    parser.add_argument(
        "--url",
        default="ws://127.0.0.1:8790/live",
        help="local streaming WebSocket URL (default: %(default)s)",
    )
    parser.add_argument("--language", default="mandarin")
    arguments = parser.parse_args()

    pcm = read_pcm(arguments.audio)
    url = urlsplit(arguments.url)
    origin_port = int(url.port or 80) - 1
    origin = "http://{}:{}".format(url.hostname, origin_port)
    partial_count = 0
    sender_errors = []

    with connect(arguments.url, origin=origin, open_timeout=20) as socket:
        socket.send(
            json.dumps(
                {"type": "start", "language": arguments.language}
            )
        )
        ready = json.loads(socket.recv(timeout=60))
        if ready.get("type") != "ready":
            raise RuntimeError(ready.get("error", "流式服务未就绪。"))
        print(
            "stream ready:",
            ready["language"],
            json.dumps(ready.get("timings", {}), ensure_ascii=True),
        )

        def send_audio():
            try:
                for offset in range(0, len(pcm), 640):
                    frame = pcm[offset : offset + 640]
                    socket.send(frame)
                    time.sleep(len(frame) / 32000)
                socket.send(json.dumps({"type": "stop"}))
            except Exception as exc:
                sender_errors.append(exc)

        sender = threading.Thread(target=send_audio, daemon=True)
        sender.start()
        final = None
        while final is None:
            message = json.loads(socket.recv(timeout=90))
            if message.get("type") == "partial":
                partial_count += 1
                print(
                    "partial:",
                    json.dumps(message.get("transcript", ""), ensure_ascii=True),
                )
            elif message.get("type") == "final":
                final = message
            elif message.get("type") == "error":
                raise RuntimeError(message.get("error", "识别失败。"))
        sender.join(timeout=2)
        if sender_errors:
            raise RuntimeError(str(sender_errors[0]))

    print("partial count:", partial_count)
    print("final text:", json.dumps(final.get("text", ""), ensure_ascii=True))
    print(
        "final timings:",
        json.dumps(final.get("timings", {}), ensure_ascii=True),
    )


if __name__ == "__main__":
    main()
