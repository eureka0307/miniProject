"""비밀 정보 보호 테스트 (AC8). 네트워크에 접속하지 않습니다.

AC8: 캡처한 LLM 프롬프트, 앱 로그, git 추적 파일 어디에서도 GARMIN_EMAIL, GARMIN_PASSWORD,
토큰 값이 나오지 않는다(테스트용 표식 값을 심어 검사). `.gitignore`에 `.env`, 토큰 폴더,
SQLite 캐시가 들어 있다.

- 표식 값은 실행할 때마다 새로 만들어 환경 변수에 심습니다. 소스 파일에는 표식 값이 없습니다.
- 실제 비밀값 검사(`test_tracked_files_have_no_real_secrets`)는 앱과 같은 방식(`config.load_env`)으로
  값을 메모리에만 올려 비교합니다. 실패하면 파일 경로만 보여 주고 값은 출력하지 않습니다.
"""

import asyncio
import io
import json
import logging
import os
import subprocess
import uuid
from pathlib import Path

import pytest
from langchain_core.messages import ToolMessage

from fakes import ANALYTICS, scripted, vendor_tools
from garmin_fitness import config
from garmin_fitness.agent import graph
from garmin_fitness.logging_setup import SECRET_ENV_VARS, mask_text, setup_logging
from garmin_fitness.sanitize import sanitize_content

PROJECT = Path(__file__).resolve().parents[1]
TOKEN_DIR = Path.home() / ".garminconnect"


@pytest.fixture
def markers(monkeypatch) -> dict[str, str]:
    """비밀 환경 변수마다 이번 실행에서만 쓰는 표식 값을 심습니다."""
    tag = uuid.uuid4().hex[:12]
    values = {
        "GARMIN_EMAIL": f"marker.{tag}@example.com",
        "GARMIN_PASSWORD": f"MarkerPw-{tag}",
        "AWS_ACCESS_KEY_ID": f"MARKERKEY{tag.upper()}",
        "AWS_SECRET_ACCESS_KEY": f"marker-secret-{tag}",
        "AWS_SESSION_TOKEN": f"marker-session-{tag}",
        "AWS_BEARER_TOKEN_BEDROCK": f"marker-bearer-{tag}",
    }
    assert set(values) == set(SECRET_ENV_VARS)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    values["oauth_token"] = f"marker-oauth-{tag}"  # 토큰 파일 값 흉내
    return values


def leaked(text: str, values: dict[str, str]) -> list[str]:
    """text에 나온 표식의 '이름'만 돌려줍니다(값은 돌려주지 않음)."""
    return sorted(name for name, value in values.items() if value in text)


# ── .gitignore ──────────────────────────────────────────────────────────────


def test_gitignore_lists_env_token_dir_and_cache():
    lines = PROJECT.joinpath(".gitignore").read_text(encoding="utf-8").splitlines()
    for entry in (".env", ".garminconnect/", "*.sqlite", "data/"):
        assert entry in lines


def test_git_ignores_secret_and_cache_paths():
    paths = [".env", ".env.local", ".garminconnect/oauth1_token.json", "data/fitness.sqlite", "x.sqlite"]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", *paths],
        cwd=PROJECT, capture_output=True, text=True, check=False,
    )
    assert sorted(result.stdout.split()) == sorted(paths)


# ── 캡처한 LLM 프롬프트 ─────────────────────────────────────────────────────


def test_llm_prompt_contains_no_secret(markers):
    """시스템 프롬프트·질문·도구 응답까지 모델에 들어간 모든 메시지에 표식이 없어야 합니다."""
    response = {
        "activityId": 1,
        "displayName": markers["GARMIN_EMAIL"],
        "email": markers["GARMIN_EMAIL"],
        "userName": markers["GARMIN_EMAIL"],
        "description": f"memo {markers['GARMIN_EMAIL']} pw {markers['GARMIN_PASSWORD']}",
        "note": f"oauth_token={markers['oauth_token']}",
        "distance": 5000.0,
    }
    model = scripted([("get_activity_detail", {"activity_id": 1})], "끝")
    agent = graph.build_agent(ANALYTICS, vendor_tools([], {"get_activity_detail": response}), model=model)
    result = asyncio.run(agent.ainvoke({"messages": [("user", "최근 활동은?")]}))

    assert model.seen, "모델이 호출되지 않음"
    assert leaked(model.seen_text(), markers) == []
    # 운동 데이터는 그대로 갑니다.
    assert "distance" in model.seen_text() and "5000.0" in model.seen_text()
    # 원문 구조화 응답(artifact)도 남기지 않습니다.
    assert all(m.artifact is None for m in result["messages"] if isinstance(m, ToolMessage))


def test_sanitize_masks_secret_values_in_plain_text(markers):
    text = f"login {markers['GARMIN_EMAIL']} / {markers['GARMIN_PASSWORD']}"
    assert leaked(json.dumps(sanitize_content(text)), markers) == []


# ── 앱 로그 ─────────────────────────────────────────────────────────────────


def test_app_log_contains_no_secret(markers):
    buf = io.StringIO()
    handler = setup_logging(stream=buf)
    log = logging.getLogger("garmin_fitness.test")
    try:
        log.info("로그인 시도 %s", markers["GARMIN_EMAIL"])
        log.warning("password=%s", markers["GARMIN_PASSWORD"])
        log.info("aws %s %s", markers["AWS_ACCESS_KEY_ID"], markers["AWS_SECRET_ACCESS_KEY"])
        log.info({"oauth_token": markers["oauth_token"], "session": markers["AWS_SESSION_TOKEN"]})
        log.info("Authorization: Bearer %s", markers["AWS_BEARER_TOKEN_BEDROCK"])
        try:
            raise RuntimeError(f"auth failed for {markers['GARMIN_EMAIL']}")
        except RuntimeError:
            log.exception("동기화 실패")
    finally:
        logging.getLogger().removeHandler(handler)

    output = buf.getvalue()
    assert "로그인 시도" in output and "동기화 실패" in output
    assert leaked(output, markers) == []


def test_mask_text_masks_secret_shapes_without_env():
    """환경 변수에 없는 값도 모양(이메일, AWS 키, 토큰 키-값)으로 가립니다."""
    text = 'a@b.com AKIAABCDEFGHIJKLMNOP {"access_token": "abc123"} password=hunter2'
    masked = mask_text(text)
    for value in ("a@b.com", "AKIAABCDEFGHIJKLMNOP", "abc123", "hunter2"):
        assert value not in masked


# ── git 추적 파일 ───────────────────────────────────────────────────────────


def tracked_texts() -> dict[str, str]:
    names = subprocess.run(
        ["git", "ls-files", "-z"], cwd=PROJECT, capture_output=True, text=True, check=True
    ).stdout.split("\0")
    texts = {}
    for name in filter(None, names):
        path = PROJECT / name
        if path.is_file():
            texts[name] = path.read_bytes().decode("utf-8", errors="ignore")
    return texts


def test_tracked_files_contain_no_markers(markers):
    hits = {name: leaked(text, markers) for name, text in tracked_texts().items()}
    assert {n: h for n, h in hits.items() if h} == {}


def token_values() -> list[str]:
    """~/.garminconnect 토큰 파일의 문자열 값(16자 이상). 없으면 빈 목록."""
    values: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and len(o) >= 16:
            values.append(o)

    for f in TOKEN_DIR.glob("*.json") if TOKEN_DIR.is_dir() else []:
        try:
            walk(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return values


def test_tracked_files_have_no_real_secrets():
    """실제 .env 값과 토큰 값이 git 추적 파일에 없는지 봅니다. 값은 메모리에서만 비교합니다."""
    saved = dict(os.environ)
    try:
        for name in SECRET_ENV_VARS:
            os.environ.pop(name, None)
        config.load_env()
        secrets = [os.environ[n] for n in SECRET_ENV_VARS if len(os.environ.get(n, "")) >= 4]
    finally:
        os.environ.clear()
        os.environ.update(saved)
    secrets += token_values()
    if not secrets:
        pytest.skip(".env와 토큰 파일이 없어 실제 값 검사를 건너뜀")

    leaking_files = sorted(
        name for name, text in tracked_texts().items() if any(s in text for s in secrets)
    )
    assert leaking_files == []
