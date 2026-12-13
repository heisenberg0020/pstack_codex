"""Single-request client for the Arena's DeepSeek roles."""

from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import re
import stat


class DeepSeekError(Exception):
    pass


_KEY_ENV = "DEEPSEEK_API_KEY"
_KEY_PATH = "~/.config/poteto/deepseek-api-key"
_KEY_LIMIT = 4096
_MODELS = ("deepseek-v4-pro", "deepseek-flash")
_USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


def _credential() -> tuple[str, str]:
    source = _KEY_ENV
    key = os.environ.get(source)
    if key is None:
        source = _KEY_PATH
        try:
            path = Path(source).expanduser()
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                    raise DeepSeekError("Unsafe DeepSeek API key file")
                key = file.read(_KEY_LIMIT + 3).decode("ascii")
        except FileNotFoundError:
            raise DeepSeekError("DeepSeek API key is missing") from None
        except (OSError, RuntimeError, UnicodeError):
            raise DeepSeekError("Unable to read DeepSeek API key file") from None
        if key.endswith("\r\n"):
            key = key[:-2]
        else:
            key = key.removesuffix("\n")
    if len(key) > _KEY_LIMIT or not re.fullmatch(r"[A-Za-z0-9._~+/\-]+=*", key):
        raise DeepSeekError("Invalid DeepSeek API key")
    return source, key


def key_source() -> str:
    source, _ = _credential()
    return source


def _completion(payload: object, model: str) -> dict:
    if not isinstance(payload, dict) or payload.get("model") != model:
        raise DeepSeekError("Unexpected DeepSeek response model or format")
    request_id = payload.get("id")
    if not isinstance(request_id, str) or not request_id.strip():
        raise DeepSeekError("Missing DeepSeek request ID")
    choices = payload.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise DeepSeekError("Unexpected DeepSeek response choices")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise DeepSeekError("DeepSeek response was truncated")
    if choice.get("finish_reason") != "stop":
        raise DeepSeekError("DeepSeek response did not finish normally")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise DeepSeekError("Missing DeepSeek response text")
    usage = payload.get("usage", {})
    if not isinstance(usage, dict):
        raise DeepSeekError("Unexpected DeepSeek response usage")
    counts = {
        field: usage[field] for field in _USAGE_FIELDS
        if type(usage.get(field)) is int and usage[field] >= 0
    }
    return {"id": request_id, "model": model, "content": content, "usage": counts}


def complete(model: str, system: str, user: str, max_tokens: int) -> dict:
    if model not in _MODELS:
        raise DeepSeekError("Unsupported DeepSeek model")
    if type(max_tokens) is not int or max_tokens <= 0:
        raise DeepSeekError("Invalid DeepSeek max_tokens")
    if not isinstance(system, str) or not isinstance(user, str):
        raise DeepSeekError("Expected DeepSeek messages as text")
    _, key = _credential()
    body = json.dumps({
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "thinking": {"type": "enabled"},
        "reasoning_effort": "high",
        "stream": False,
        "max_tokens": max_tokens,
    }).encode("utf-8")
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        with closing(http.client.HTTPSConnection("api.deepseek.com", timeout=120)) as connection:
            connection.request("POST", "/chat/completions", body=body, headers=headers)
            response = connection.getresponse()
            if response.status != 200:
                raise DeepSeekError(f"DeepSeek returned HTTP {response.status}")
            raw = response.read()
    except (OSError, http.client.HTTPException):
        raise DeepSeekError("DeepSeek HTTPS request failed") from None
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise DeepSeekError("Invalid DeepSeek response JSON") from None
    return _completion(payload, model)
