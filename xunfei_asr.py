import base64
import hashlib
import hmac
import json
import os
import struct
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import requests
import websocket


UPS_HOST = "ups.xfyun.cn"
UPS_URL = "https://ups.xfyun.cn/v2/users/unique_user"
IAT_HOST = "100ime-iat-api.xfyun.cn"
IAT_NICHE_HOST = "iat-niche-api.xfyun.cn"
IAT_PATH = "/v2/iat"
SAMPLE_RATE = 16000
FRAME_SAMPLES = 320
FRAME_BYTES = FRAME_SAMPLES * 2
PAD_FRONT_MS = 200
REQUEST_TIMEOUT_SECONDS = 25

LANGUAGES = {
    "mandarin": {"label": "普通话", "engine": "sms16k"},
    "english": {"label": "英语", "engine": "sms-en16k"},
    "cantonese": {"label": "粤语", "engine": "cantonese-ed16k"},
    "northeast": {"label": "东北话", "engine": "dongbeiese16k"},
    "henan": {"label": "河南话", "engine": "henanese16k"},
    "tianjin": {"label": "天津话", "engine": "tianjinese16k"},
    "changsha": {"label": "长沙话", "engine": "changshanese16k"},
    "shandong": {"label": "山东话", "engine": "shandongnese16k"},
    "wuhan": {"label": "武汉话", "engine": "wuhanese16k"},
    "hefei": {"label": "合肥话", "engine": "hefeinese16k"},
    "nanchang": {"label": "南昌话", "engine": "nanchangnese16k"},
    "hebei": {"label": "河北话", "engine": "hebeinese16k"},
    "minnan": {"label": "闽南话", "engine": "minnanese16k"},
    "hakka": {"label": "客家话", "engine": "hakkanese16k"},
    "guizhou": {"label": "贵州话", "engine": "guizhounese16k"},
    "gansu": {"label": "甘肃话", "engine": "gansunese16k"},
    "ningxia": {"label": "宁夏话", "engine": "ningxianese16k"},
    "taiwanese": {"label": "台湾话", "engine": "taiwanese"},
    "yunnan": {"label": "云南话", "engine": "yunnanese16k"},
    "taiyuan": {"label": "太原话", "engine": "taiyuanese16k"},
    "shanxi": {"label": "山西话", "engine": "shanxinese16k"},
    "wanbei": {"label": "皖北话", "engine": "wanbeinese"},
    "shanghai": {"label": "上海话", "engine": "shanghainese16k"},
    "suzhou": {"label": "苏州话", "engine": "suzhounese"},
    "nanjing": {"label": "南京话", "engine": "nankinese16k"},
    "tibetan": {"label": "藏语", "engine": "tibetan16k"},
    "uyghur": {"label": "维吾尔语", "engine": "uyghur16k"},
    "yi": {"label": "彝语", "engine": "yinese"},
    "zhuang": {"label": "壮语", "engine": "zhuangnese"},
    "japanese": {"label": "日语", "language": "ja_jp"},
    "korean": {"label": "韩语", "language": "ko_kr"},
    "russian": {"label": "俄语", "language": "ru-ru"},
    "german": {"label": "德语", "language": "de_DE"},
    "french": {"label": "法语", "language": "fr_fr"},
    "spanish": {"label": "西班牙语", "language": "es_es"},
    "portuguese": {"label": "葡萄牙语", "language": "pt_PT"},
    "italian": {"label": "意大利语", "language": "it_IT"},
    "thai": {"label": "泰语", "language": "th_TH"},
    "vietnamese": {"label": "越南语", "language": "vi_VN"},
    "indonesian": {"label": "印尼语", "language": "id_ID"},
    "arabic": {"label": "阿拉伯语", "language": "ar_il"},
    "hindi": {"label": "印地语", "language": "hi_in"},
    "turkish": {"label": "土耳其语", "language": "tr_TR"},
}


class ASRError(Exception):
    pass


@dataclass(frozen=True)
class Credentials:
    api_key: str
    api_secret: str
    app_id: str

    @classmethod
    def from_environment(cls):
        return cls(
            api_key=os.environ.get("XUNFEI_API_KEY", "").strip(),
            api_secret=os.environ.get("XUNFEI_API_SECRET", "").strip(),
            app_id=os.environ.get("XUNFEI_APP_ID", "").strip(),
        )

    def missing_names(self):
        values = {
            "XUNFEI_API_KEY": self.api_key,
            "XUNFEI_API_SECRET": self.api_secret,
            "XUNFEI_APP_ID": self.app_id,
        }
        return [
            name
            for name, value in values.items()
            if not value or value.startswith("replace-with-")
        ]


def _signature(secret, host, date, request_line):
    content = "host: {}\ndate: {}\n{}".format(host, date, request_line)
    digest = hmac.new(
        secret.encode("utf-8"), content.encode("utf-8"), hashlib.sha256
    ).digest()
    return base64.b64encode(digest).decode("ascii")


def _authorization(credentials, host, date, request_line, username=False):
    signature = _signature(
        credentials.api_secret, host, date, request_line
    )
    key_name = "username" if username else "api_key"
    plain = (
        'hmac {}="{}", algorithm="hmac-sha256", '
        'headers="host date request-line", signature="{}"'
    ).format(key_name, credentials.api_key, signature)
    return plain


def _gmt_date():
    return time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())


def _websocket_url(credentials, host, date):
    request_line = "GET {} HTTP/1.1".format(IAT_PATH)
    authorization_text = _authorization(
        credentials, host, date, request_line, username=True
    )
    authorization = base64.b64encode(
        authorization_text.encode("utf-8")
    ).decode("ascii")
    return "wss://{}{}?date={}&host={}&authorization={}".format(
        host,
        IAT_PATH,
        quote(date, safe=""),
        quote(host, safe=""),
        quote(authorization, safe=""),
    )


class XunfeiCloudASR:
    def __init__(self, credentials, uid_path):
        self.credentials = credentials
        self.uid_path = Path(uid_path)
        self.session = requests.Session()
        self.uid = None

    def _read_uid(self):
        try:
            value = self.uid_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if value and value.isdigit() and len(value) <= 24:
            return value
        return None

    def _save_uid(self, value):
        self.uid_path.parent.mkdir(parents=True, exist_ok=True)
        self.uid_path.write_text(value, encoding="utf-8")

    def register_device(self):
        started = time.perf_counter()
        saved_uid = self._read_uid()
        if saved_uid:
            self.uid = saved_uid
            return {
                "registration_ms": 0.0,
                "uid_reused": True,
            }

        date = _gmt_date()
        request_line = "POST /v2/users/unique_user HTTP/1.1"
        authorization = _authorization(
            self.credentials, UPS_HOST, date, request_line
        )
        unique_id = "{}{:05d}".format(
            int(time.time() * 1000), uuid.uuid4().int % 100000
        )
        body = json.dumps(
            {
                "app_id": self.credentials.app_id,
                "outmode": "auth",
                "unique_id": unique_id,
            },
            separators=(",", ":"),
        )
        digest = base64.b64encode(
            hashlib.sha256(body.encode("utf-8")).digest()
        ).decode("ascii")
        headers = {
            "Accept": "application/json;version=1.0",
            "Authorization": authorization,
            "Content-Type": "application/json",
            "Date": date,
            "Digest": "SHA-256={}".format(digest),
            "Host": UPS_HOST,
        }

        try:
            response = self.session.post(
                UPS_URL, data=body, headers=headers, timeout=(5, 12)
            )
        except requests.RequestException as exc:
            raise ASRError(
                "设备注册请求失败。请检查网络与服务端配置。"
            ) from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise ASRError("设备注册返回了无法解析的响应。") from exc
        if not isinstance(payload, dict):
            raise ASRError("设备注册返回了无法解析的响应。")
        if not response.ok or str(payload.get("code")) != "0":
            raise ASRError(
                "设备注册失败，服务端 code 为 {}。".format(
                    payload.get("code", "unknown")
                )
            )

        self.uid = unique_id
        try:
            self._save_uid(unique_id)
        except OSError as exc:
            raise ASRError("无法保存本地设备标识，请检查项目目录权限。") from exc

        return {
            "registration_ms": _elapsed_ms(started),
            "uid_reused": False,
        }

    def recognize(self, pcm_16k, language_id):
        if language_id not in LANGUAGES:
            raise ASRError("不支持所选识别语言。")
        if not pcm_16k or len(pcm_16k) % 2:
            raise ASRError("音频数据为空或格式无效。")
        if self.credentials.missing_names():
            raise ASRError("服务端缺少讯飞凭据，请检查本地 .env 配置。")

        timings = {}
        registration = self.register_device()
        timings.update(registration)

        pcm = (b"\x00" * (SAMPLE_RATE * 2 * PAD_FRONT_MS // 1000)) + pcm_16k
        timings["audio_seconds"] = len(pcm_16k) / (SAMPLE_RATE * 2)

        encoding_started = time.perf_counter()
        opus_frames = self._encode_opus(pcm)
        timings["encode_ms"] = _elapsed_ms(encoding_started)
        if not opus_frames:
            raise ASRError("音频编码没有生成数据。")

        language = LANGUAGES[language_id]
        host = IAT_NICHE_HOST if "language" in language else IAT_HOST
        date = _gmt_date()
        url = _websocket_url(self.credentials, host, date)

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

        first_frame = {
            "business": business,
            "common": {
                "app.ver": "3.0.1750",
                "app_id": self.credentials.app_id,
                "device.imei": device_id,
                "device.imsi": device_id,
                "device_id": device_id,
                "uid": self.uid,
            },
            "data": {
                "audio": base64.b64encode(opus_frames[0]).decode("ascii"),
                "encoding": "opus-wb",
                "format": "audio/L16;rate=16000",
                "status": 1,
            },
        }

        provider_started = time.perf_counter()
        try:
            connection = websocket.create_connection(
                url, timeout=REQUEST_TIMEOUT_SECONDS
            )
        except (websocket.WebSocketException, OSError, TimeoutError) as exc:
            raise ASRError(
                "讯飞识别 WebSocket 连接失败。请检查网络与服务端配置。"
            ) from exc
        timings["connect_ms"] = _elapsed_ms(provider_started)

        result_text = ""
        first_result_ms = None
        message_count = 0
        send_started = time.perf_counter()
        try:
            connection.send(json.dumps(first_frame, separators=(",", ":")))
            for frame in opus_frames[1:]:
                connection.send(
                    json.dumps(
                        {
                            "data": {
                                "audio": base64.b64encode(frame).decode("ascii"),
                                "encoding": "opus-wb",
                                "format": "audio/L16;rate=16000",
                                "status": 1,
                            }
                        },
                        separators=(",", ":"),
                    )
                )
            connection.send(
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
            timings["send_ms"] = _elapsed_ms(send_started)

            while True:
                try:
                    raw_message = connection.recv()
                except websocket.WebSocketTimeoutException as exc:
                    raise ASRError("讯飞识别等待超时。") from exc
                if not raw_message:
                    raise ASRError("讯飞识别连接提前关闭。")
                try:
                    message = json.loads(raw_message)
                except (TypeError, ValueError) as exc:
                    raise ASRError("讯飞识别返回了无法解析的响应。") from exc
                if not isinstance(message, dict):
                    raise ASRError("讯飞识别返回了无法解析的响应。")

                message_count += 1
                code = message.get("code")
                if code not in (None, 0, "0"):
                    self._clear_uid()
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
                    if first_result_ms is None:
                        first_result_ms = _elapsed_ms(provider_started)
                    result_text += text

                if data.get("status") in (2, "2"):
                    break
        except (
            websocket.WebSocketException,
            OSError,
            TimeoutError,
        ) as exc:
            raise ASRError("讯飞识别连接中断。") from exc
        finally:
            connection.close()

        timings["first_result_ms"] = first_result_ms
        timings["provider_ms"] = _elapsed_ms(provider_started)
        timings["message_count"] = message_count
        return result_text.strip(), timings

    def _clear_uid(self):
        self.uid = None
        try:
            self.uid_path.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _encode_opus(pcm):
        try:
            import opuslib
        except ImportError as exc:
            raise ASRError(
                "未安装 opuslib，请安装 requirements.txt 中的依赖。"
            ) from exc

        try:
            encoder = opuslib.Encoder(SAMPLE_RATE, 1, "audio")
        except (OSError, RuntimeError) as exc:
            raise ASRError(
                "未找到 libopus 动态库，请安装或配置 libopus。"
            ) from exc

        frames = []
        for offset in range(0, len(pcm), FRAME_BYTES):
            frame = pcm[offset : offset + FRAME_BYTES]
            if len(frame) < FRAME_BYTES:
                frame += b"\x00" * (FRAME_BYTES - len(frame))
            encoded = encoder.encode(frame, FRAME_SAMPLES)
            frames.append(struct.pack(">H", len(encoded)) + encoded)
        return frames


def _elapsed_ms(started):
    return round((time.perf_counter() - started) * 1000, 2)
