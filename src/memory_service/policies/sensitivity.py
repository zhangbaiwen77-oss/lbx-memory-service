import re
from dataclasses import dataclass

from memory_service.core.enums import SensitivityLevel

_PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.I)),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b")),
    ("github_token", re.compile(r"\bghp_[A-Za-z0-9]{20,}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("aws_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{10,}", re.I)),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b")),
    (
        "secret_assignment",
        re.compile(
            r"\b(password|passwd|pwd|secret|token|api[_-]?key)\s*[:=]\s*\S+", re.I
        ),
    ),
    ("connection_string", re.compile(r"://[^/\s:@]+:[^/\s@]+@")),
    ("cn_password", re.compile(r"(密码|口令|密钥)\s*[:：=]\s*\S+")),
    ("id_card", re.compile(r"\b\d{17}[\dXx]\b")),
    ("bank_card", re.compile(r"\b\d{16,19}\b")),
    ("phone_cn", re.compile(r"\b1[3-9]\d{9}\b")),
]


@dataclass(frozen=True)
class ScanResult:
    hard_block: bool
    matched: tuple[str, ...]
    level: SensitivityLevel


def scan_text(text: str) -> ScanResult:
    matched = tuple(name for name, pattern in _PATTERNS if pattern.search(text))
    if matched:
        return ScanResult(True, matched, SensitivityLevel.RESTRICTED)
    return ScanResult(False, (), SensitivityLevel.INTERNAL)
