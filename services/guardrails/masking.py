import re
from typing import Any

from .answer import MaskReport

MASK = "***masked***"

# (kind, pattern). Group 1, when present, is a prefix that is kept.
_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("connection_string", re.compile(r"(?i)((?:password|pwd|accountkey|sharedaccesskey)=)[^;\"\s]+")),
    ("jwt", re.compile(r"()eyJ[\w-]+\.[\w-]+\.[\w-]+")),
    ("sas_signature", re.compile(r"(?i)(sig=)[\w%]+")),
    ("key", re.compile(r"(?i)((?:key|secret|token)[\"'=:\s]+)[A-Za-z0-9+/_-]{24,}")),
]


# Field names whose values are credentials whatever the value looks like. Keys are compared
# lower-cased with "-", "_", "." and spaces removed. A bare "key" is not included: it is a Jira issue key.
_SENSITIVE_EXACT = {"apikey", "accesskey", "accountkey", "primarykey", "secondarykey", "subscriptionkey",
                    "privatekey", "sharedaccesskey", "signingkey", "masterkey", "storagekey"}
_SENSITIVE_SUFFIXES = ("password", "passwd", "pwd", "secret", "token", "credential", "credentials",
                       "connectionstring", "apikey", "accesskey", "accountkey", "privatekey", "sastoken")


def _sensitive(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    n = re.sub(r"[-_.\s]", "", name.lower())
    return n in _SENSITIVE_EXACT or n.endswith(_SENSITIVE_SUFFIXES)


def _mask_str(text: str, found: list[str]) -> tuple[str, int]:
    count = 0
    for kind, pattern in _PATTERNS:
        text, n = pattern.subn(lambda m: m.group(1) + MASK, text)
        if n:
            count += n
            if kind not in found:
                found.append(kind)
    return text, count


def mask(value: Any) -> tuple[Any, MaskReport]:
    """Return a copy of value with secrets replaced, and what was found."""
    found: list[str] = []
    total = 0

    def walk(v: Any) -> Any:
        nonlocal total
        if isinstance(v, str):
            masked, n = _mask_str(v, found)
            total += n
            return masked
        if isinstance(v, dict):
            out = {}
            for k, x in v.items():
                if _sensitive(k) and isinstance(x, (str, int, float)) and not isinstance(x, bool) and x != "":
                    out[k] = MASK
                    total += 1
                    if "sensitive_field" not in found:
                        found.append("sensitive_field")
                else:
                    out[k] = walk(x)
            return out
        if isinstance(v, list):
            return [walk(x) for x in v]
        return v

    result = walk(value)
    return result, MaskReport(count=total, found=found)
