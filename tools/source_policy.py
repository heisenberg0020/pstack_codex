"""Shared checks for selected source paths, source text and diagnostics."""
import json
import re

PRIVATE = re.compile(r"(?:^|[/_.-])(?:env|credentials?|tokens?|secrets?|keychain|passwords?|"
                     r"private[-_]?key|auth[-_]?token|api[-_]?key|node_modules)(?:[/_.-]|$)", re.I)
SENSITIVE = re.compile(r"-----BEGIN [^-\n]*PRIVATE KEY-----|\b(?:sk-|gh[pousr]_|github_pat_)[\w-]{16,}"
                       r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bBearer\s+[a-z0-9._~+/-]{16,}"
                       r"|://[^/\s:]+:[^/\s@]+@"
                       r"|(?:password|api[_-]?key|secret|token)['\"]?\s*[:=]\s*['\"][^'\"]{5,}"
                       r"|(?:/Users/|/home/|[A-Z]:\\Users\\)", re.I)


def require(check, reason):
    if not check:
        raise ValueError(reason)


def check_disclosure(data):
    require(not SENSITIVE.search(json.dumps(data, ensure_ascii=False).replace('\\"', '"')),
            "Potentially private material in selected text or diagnostics")


def tested_path(path):
    return bool(re.search(r"(^|/)(?:tests?/|test_|smoke[.]|test[.]|[^/]+[.](?:test|spec)[.])", path))
