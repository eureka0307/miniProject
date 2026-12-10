"""도구 응답을 모델에 넘기기 전에 신원 정보를 지웁니다 (DESIGN.md 7장, SERVICE.md 4-1).

- 지우는 키 (`IDENTITY_KEYS`, 이름이 정확히 같은 키를 깊이와 상관없이 지움)
  - vendor `strip_pii`의 키 전부. vendor 도구 중 일부만 `strip_pii`를 부르므로 앱에서도 한 번 더 지웁니다.
  - 앱이 더하는 키: `deviceId`(기기 고유 번호), 이메일·사용자 이름 계열 키
- 남기는 것: 운동 데이터(활동, 심박, 수면 등)와 `activityId` 같은 기록 ID.
  `activityId`는 활동 상세를 이어서 조회할 때 필요합니다.
  `dailySleepDTO.id`는 수면 기록 번호이고 신원 정보가 아니어서 남깁니다(Task 7, 2026-12-10).
- 문자열 값 안의 이메일 주소와 알려진 비밀값은 `***`로 가립니다(`logging_setup.mask_text`).
"""

import json
from typing import Any

from garmin_fitness.logging_setup import mask_text

# vendor garmin_mcp/sanitize.py의 PII_KEYS (커밋 bead78a)
VENDOR_PII_KEYS = frozenset({
    "ownerId",
    "ownerFullName",
    "ownerDisplayName",
    "ownerProfileImageUrlLarge",
    "ownerProfileImageUrlMedium",
    "ownerProfileImageUrlSmall",
    "userId",
    "userProfilePK",
    "userProfilePk",
    "userProfileId",
    "profileId",
    "profileNumber",
    "userPro",
    "userRoles",
    "displayName",
    "fullName",
    "profileImgNameLarge",
    "profileImgNameMedium",
    "profileImgNameSmall",
    "startLatitude",
    "startLongitude",
    "endLatitude",
    "endLongitude",
})

# 앱이 더 지우는 키
APP_IDENTITY_KEYS = frozenset({
    "deviceId",
    "email",
    "emailAddress",
    "userName",
    "username",
})

IDENTITY_KEYS = VENDOR_PII_KEYS | APP_IDENTITY_KEYS


def strip_identity(data: Any) -> Any:
    """딕셔너리·리스트를 돌며 신원 키를 지우고 문자열은 가립니다. 원본은 바꾸지 않습니다."""
    if isinstance(data, dict):
        return {k: strip_identity(v) for k, v in data.items() if k not in IDENTITY_KEYS}
    if isinstance(data, list):
        return [strip_identity(item) for item in data]
    if isinstance(data, str):
        return mask_text(data)
    return data


def sanitize_text(text: str) -> str:
    """도구 응답 텍스트 하나를 정리합니다. JSON이면 키를 지우고, 아니면 문자열만 가립니다."""
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return mask_text(text)
    return json.dumps(strip_identity(data), ensure_ascii=False)


def sanitize_content(content: Any) -> Any:
    """ToolMessage.content를 정리합니다. 문자열 또는 MCP 어댑터가 만드는 블록 리스트를 받습니다."""
    if isinstance(content, str):
        return sanitize_text(content)
    if isinstance(content, list):
        out = []
        for block in content:
            if isinstance(block, str):
                out.append(sanitize_text(block))
            elif isinstance(block, dict) and block.get("type") == "text":
                out.append({**block, "text": sanitize_text(block.get("text", ""))})
            else:
                out.append(strip_identity(block))
        return out
    return strip_identity(content)
