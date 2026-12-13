"""Test the DeepSeek client with a temporary HOME and a fake HTTPS connection."""

import http.client
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from arena_deepseek import DeepSeekError, complete, key_source


ENV_KEY = "DEEPSEEK_API_KEY"
FILE_SOURCE = "~/.config/poteto/deepseek-api-key"
FAKE_KEY = "sk-fake.+_token-001"
MODELS = ("deepseek-v4-pro", "deepseek-flash")


def completion(model=MODELS[0]):
    return {
        "id": "request-1",
        "model": model,
        "choices": [{"finish_reason": "stop", "message": {
            "content": " 答案\n", "reasoning_content": "separate reasoning",
        }}],
        "usage": {"prompt_tokens": 0, "completion_tokens": 12, "total_tokens": 12,
                  "prompt_cache_hit_tokens": 4},
        "extra": "provider data",
    }


class DeepSeekTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}, clear=True))
        self.key_path = home / ".config" / "poteto" / "deepseek-api-key"
        self.key_path.parent.mkdir(parents=True)
        self.https = self.enterContext(patch("arena_deepseek.http.client.HTTPSConnection"))
        self.connection = self.https.return_value
        self.response = self.connection.getresponse.return_value
        self.response.status = 200

    def write_key_file(self, data):
        self.key_path.write_bytes(data)
        self.key_path.chmod(0o600)

    def set_response(self, payload):
        self.response.read.return_value = json.dumps(payload).encode("utf-8")

    def test_key_sources_and_precedence(self):
        with self.assertRaises(DeepSeekError):
            key_source()
        self.write_key_file(b"sk-file\r\n")
        self.assertEqual(key_source(), FILE_SOURCE)
        self.set_response(completion())
        complete(MODELS[0], "system", "user", 32)
        self.assertEqual(self.connection.request.call_args.kwargs["headers"]["Authorization"], "Bearer sk-file")
        with patch.dict(os.environ, {ENV_KEY: FAKE_KEY}):
            self.assertEqual(key_source(), ENV_KEY)
        for invalid in ("", "bad key", "sk-valid\n", "sk-valid\r\nvalue", "sk-café", "key:any"):
            with self.subTest(invalid=invalid), patch.dict(os.environ, {ENV_KEY: invalid}):
                with self.assertRaises(DeepSeekError) as error:
                    key_source()
                if invalid:
                    self.assertNotIn(invalid, str(error.exception))

    def test_file_refuses_bad_content(self):
        for data in (b"", b"\n", b"sk-one\nsk-two", b"sk-one\n\n", b" sk-spaces\n", b"\xff", b"a" * 4097):
            with self.subTest(data=data[:16]):
                self.write_key_file(data)
                with self.assertRaises(DeepSeekError):
                    key_source()

    def test_file_refuses_group_or_other_permissions(self):
        self.write_key_file(b"sk-file\n")
        for mode in (0o640, 0o604, 0o610):
            with self.subTest(mode=mode):
                self.key_path.chmod(mode)
                with self.assertRaises(DeepSeekError):
                    key_source()

    def test_file_refuses_symlink_fifo_directory_and_other_owner(self):
        self.write_key_file(b"sk-file\n")
        with patch("arena_deepseek.os.getuid", return_value=self.key_path.stat().st_uid + 1):
            with self.assertRaises(DeepSeekError):
                key_source()
        target = self.key_path.with_name("target")
        self.key_path.rename(target)
        self.key_path.symlink_to(target)
        with self.assertRaises(DeepSeekError):
            key_source()
        self.key_path.unlink()
        os.mkfifo(self.key_path, 0o600)
        with self.assertRaises(DeepSeekError):
            key_source()
        self.key_path.unlink()
        self.key_path.mkdir(mode=0o700)
        with self.assertRaises(DeepSeekError):
            key_source()

    def test_one_https_request_and_text_only_result_for_both_models(self):
        for model in MODELS:
            with self.subTest(model=model), patch.dict(os.environ, {ENV_KEY: FAKE_KEY}):
                self.https.reset_mock()
                self.set_response(completion(model))
                result = complete(model, "系统", "用户", 1024)
                self.https.assert_called_once()
                self.assertEqual(self.https.call_args.args, ("api.deepseek.com",))
                self.assertGreater(self.https.call_args.kwargs["timeout"], 0)
                self.connection.request.assert_called_once()
                request = self.connection.request.call_args
                self.assertEqual(request.args, ("POST", "/chat/completions"))
                self.assertEqual(request.kwargs["headers"], {
                    "Authorization": f"Bearer {FAKE_KEY}", "Content-Type": "application/json",
                })
                self.assertEqual(json.loads(request.kwargs["body"]), {
                    "model": model, "stream": False, "max_tokens": 1024,
                    "messages": [{"role": "system", "content": "系统"}, {"role": "user", "content": "用户"}],
                    "thinking": {"type": "enabled"}, "reasoning_effort": "high",
                })
                self.connection.close.assert_called_once()
                self.assertEqual(result, {
                    "id": "request-1", "model": model, "content": " 答案\n",
                    "usage": {"prompt_tokens": 0, "completion_tokens": 12, "total_tokens": 12},
                })

    def test_usage_is_optional_and_invalid_counts_are_excluded(self):
        with patch.dict(os.environ, {ENV_KEY: FAKE_KEY}):
            payload = completion()
            del payload["usage"]
            self.set_response(payload)
            self.assertEqual(complete(MODELS[0], "system", "user", 32)["usage"], {})
            payload["usage"] = {"prompt_tokens": True, "completion_tokens": -5, "total_tokens": 4.0}
            self.set_response(payload)
            self.assertEqual(complete(MODELS[0], "system", "user", 32)["usage"], {})

    def test_invalid_inputs_do_not_make_requests(self):
        for model, max_tokens in (("deepseek-chat", 32), (MODELS[0], True), (MODELS[0], 0)):
            with self.subTest(model=model, max_tokens=max_tokens), self.assertRaises(DeepSeekError):
                complete(model, "system", "user", max_tokens)
        with self.assertRaises(DeepSeekError):
            complete(MODELS[0], "system", "user", 32)
        self.https.assert_not_called()

    def test_rejects_malformed_or_incomplete_completions(self):
        cases = [[], {"error": "private response"}, {**completion(), "id": " "},
                 {**completion(), "model": MODELS[1]}, {**completion(), "choices": []},
                 {**completion(), "usage": []}]
        for reason, message in (("length", {"content": "partial"}), ("content_filter", {"content": "partial"}),
                                (None, {"content": "partial"}), ("stop", {"content": " "}),
                                ("stop", {"reasoning_content": "private response"})):
            payload = completion()
            payload["choices"] = [{"finish_reason": reason, "message": message}]
            cases.append(payload)
        with patch.dict(os.environ, {ENV_KEY: FAKE_KEY}):
            for payload in cases:
                with self.subTest(payload=payload), self.assertRaises(DeepSeekError) as error:
                    self.set_response(payload)
                    complete(MODELS[0], "system", "user", 32)
                self.assertNotIn("private response", str(error.exception))
            for data in (b'{"error":"private response"', b"\xff"):
                self.response.read.return_value = data
                with self.assertRaises(DeepSeekError) as error:
                    complete(MODELS[0], "system", "user", 32)
                self.assertTrue(error.exception.__suppress_context__)
                self.assertNotIn("private response", str(error.exception))

    def test_http_errors_do_not_read_bodies_redirect_or_retry(self):
        with patch.dict(os.environ, {ENV_KEY: FAKE_KEY}):
            for status in (302, 401, 429, 503):
                with self.subTest(status=status):
                    self.https.reset_mock()
                    self.response.status = status
                    with self.assertRaises(DeepSeekError) as error:
                        complete(MODELS[0], "system", "user", 32)
                    self.assertIn(str(status), str(error.exception))
                    self.https.assert_called_once()
                    self.connection.request.assert_called_once()
                    self.connection.close.assert_called_once()
                    self.response.read.assert_not_called()

    def test_network_errors_are_safe_and_not_retried(self):
        with patch.dict(os.environ, {ENV_KEY: FAKE_KEY}):
            for failure in (TimeoutError(FAKE_KEY), http.client.IncompleteRead(FAKE_KEY.encode())):
                with self.subTest(failure=type(failure).__name__):
                    self.https.reset_mock()
                    self.response.read.side_effect = failure
                    with self.assertRaises(DeepSeekError) as error:
                        complete(MODELS[0], "system", "user", 32)
                    self.assertNotIn(FAKE_KEY, str(error.exception))
                    self.assertTrue(error.exception.__suppress_context__)
                    self.https.assert_called_once()
                    self.connection.request.assert_called_once()
                    self.connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
