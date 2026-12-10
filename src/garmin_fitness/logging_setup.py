"""비밀값을 가리는 로그 설정 (DESIGN.md 9장, AC8).

- 가리는 값
  1. 환경 변수에 올라온 비밀값: `SECRET_ENV_VARS`에 있는 이름의 값
     (`config.load_env()`가 `.env`를 올리므로 Garmin·AWS 자격 증명이 여기에 들어 있을 수 있습니다)
  2. 모양으로 알아보는 값: 이메일 주소, AWS 액세스 키 ID, `password=...`·`token: ...` 같은 키-값,
     `Bearer ...` 토큰
- 값은 비교에만 쓰고 어디에도 출력하지 않습니다.
- `setup_logging()`이 루트 로거에 마스킹 필터와 포매터를 붙입니다. 포매터는 예외 traceback까지
  최종 문자열 전체를 한 번 더 가립니다.
"""

import logging
import os
import re
import sys
from typing import IO

MASK = "***"

# 값을 가릴 환경 변수 이름
SECRET_ENV_VARS = (
    "GARMIN_EMAIL",
    "GARMIN_PASSWORD",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_BEARER_TOKEN_BEDROCK",
)

# 너무 짧은 값은 다른 글자와 우연히 겹칠 수 있어 가리지 않습니다(모양 규칙이 대신 잡습니다).
_MIN_SECRET_LEN = 4

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PATTERNS = (
    EMAIL_RE,
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"),
    # password=..., "oauth_token": "...", 'secret': '...' 처럼 키 뒤에 오는 값
    re.compile(
        r"(?i)((?:password|passwd|secret|token|access_key|api_key)[\w-]*[\"']?\s*[:=]\s*[\"']?)"
        r"[^\s\"',}]+"
    ),
)


def secret_values() -> list[str]:
    """지금 환경 변수에 있는 비밀값들. 긴 것부터 가리도록 길이 역순으로 돌려줍니다."""
    values = {os.environ.get(name, "") for name in SECRET_ENV_VARS}
    return sorted((v for v in values if len(v) >= _MIN_SECRET_LEN), key=len, reverse=True)


def mask_text(text: str) -> str:
    """문자열에서 비밀값과 비밀값 모양을 `***`로 바꿉니다."""
    for value in secret_values():
        text = text.replace(value, MASK)
    for pattern in _PATTERNS:
        if pattern.groups:
            text = pattern.sub(lambda m: m.group(1) + MASK, text)
        else:
            text = pattern.sub(MASK, text)
    return text


class SecretMaskingFilter(logging.Filter):
    """로그 레코드의 메시지(인자 포함)를 가린 문자열로 바꿉니다."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_text(record.getMessage())
        record.args = None
        return True


class SecretMaskingFormatter(logging.Formatter):
    """최종 출력(예외 traceback 포함)을 한 번 더 가립니다."""

    def format(self, record: logging.LogRecord) -> str:
        return mask_text(super().format(record))


def setup_logging(level: int = logging.INFO, stream: IO[str] | None = None) -> logging.Handler:
    """루트 로거에 마스킹 핸들러를 붙입니다. 여러 번 불러도 핸들러는 하나만 둡니다."""
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_garmin_fitness_masking", False):
            root.removeHandler(h)
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.addFilter(SecretMaskingFilter())
    handler.setFormatter(SecretMaskingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler._garmin_fitness_masking = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(level)
    return handler
