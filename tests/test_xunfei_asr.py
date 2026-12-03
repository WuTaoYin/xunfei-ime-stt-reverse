import base64
import hashlib
import hmac
import unittest
from urllib.parse import parse_qs, urlsplit

from xunfei_asr import (
    Credentials,
    LANGUAGES,
    _authorization,
    _signature,
    _websocket_url,
)


class SignatureTests(unittest.TestCase):
    def setUp(self):
        self.credentials = Credentials(
            api_key="example-key",
            api_secret="example-secret",
            app_id="example-app",
        )

    def test_signature_matches_hmac_sha256_base64(self):
        host = "ups.xfyun.cn"
        date = "Wed, 02 Dec 2026 00:00:00 GMT"
        request_line = "POST /v2/users/unique_user HTTP/1.1"
        message = "host: {}\ndate: {}\n{}".format(host, date, request_line)
        expected = base64.b64encode(
            hmac.new(
                b"example-secret",
                message.encode("utf-8"),
                hashlib.sha256,
            ).digest()
        ).decode("ascii")

        self.assertEqual(
            _signature("example-secret", host, date, request_line),
            expected,
        )

    def test_registration_authorization_is_raw_header_value(self):
        authorization = _authorization(
            self.credentials,
            "ups.xfyun.cn",
            "Wed, 02 Dec 2026 00:00:00 GMT",
            "POST /v2/users/unique_user HTTP/1.1",
        )

        self.assertTrue(authorization.startswith("hmac api_key="))

    def test_websocket_query_has_encoded_username_authorization(self):
        url = _websocket_url(
            self.credentials,
            "100ime-iat-api.xfyun.cn",
            "Wed, 02 Dec 2026 00:00:00 GMT",
        )
        query = parse_qs(urlsplit(url).query)
        authorization = base64.b64decode(
            query["authorization"][0]
        ).decode("utf-8")

        self.assertEqual(urlsplit(url).scheme, "wss")
        self.assertEqual(query["host"], ["100ime-iat-api.xfyun.cn"])
        self.assertTrue(authorization.startswith("hmac username="))

    def test_supported_languages_match_frontend_protocol_options(self):
        self.assertEqual(len(LANGUAGES), 43)
        self.assertEqual(LANGUAGES["mandarin"]["engine"], "sms16k")
        self.assertEqual(LANGUAGES["japanese"]["language"], "ja_jp")


if __name__ == "__main__":
    unittest.main()
