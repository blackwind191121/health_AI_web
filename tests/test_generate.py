"""生成案例與每日次數。"""
import json
from datetime import datetime

import pytest

from app import ai, case_generator, case_routes, config, storage
from conftest import ANSWER

PERSON = {"gender": "female", "age": 45, "personality": "溫和"}
AI_CASE = {
    "patient": {**PERSON, "patient_name": "王小美"}, "family": {**PERSON, "family_name": "王大明先生", "gender": "男"},
    "doctor": {**PERSON, "doctor_name": "Dr. Lee", "age": 60}, "nurse": {**PERSON, "nurse_name": "陳怡君"},
    "patient_answer": ANSWER,
}


@pytest.fixture
def generate(client, fake_ai, fake_db):
    fake_ai.reply = "好的：```json\n" + json.dumps(AI_CASE, ensure_ascii=False) + "\n```"
    return lambda key="request-1": client.post("/api3001/generate-json-only", json={"idempotency_key": key})


def test_case_is_saved_but_answers_stay_on_the_server(generate):
    response = generate()
    assert response.status_code == 200 and "絞痛" not in response.text
    saved = storage.load_case(7)
    assert saved["patient_answer"]["descriptors"] == "絞痛"
    assert saved["meta"]["case_id"] == response.json()["data"]["meta"]["case_id"]
    assert saved["family"]["name"] == "王大明"


def test_same_request_does_not_call_ai_again(generate, fake_ai):
    first = generate()
    assert generate().json() == first.json() and len(fake_ai.calls) == 1
    assert generate("request-2").status_code == 200 and len(fake_ai.calls) == 2
    assert generate("x").status_code == 400


def test_request_while_generating(generate, fake_ai, monkeypatch):
    monkeypatch.setitem(case_routes._running, 7, {"key": "request-1", "started": 0})
    assert generate().status_code == 202
    assert generate("request-2").status_code == 409
    assert fake_ai.calls == []


def test_daily_limit_blocks_before_calling_ai(generate, fake_ai, monkeypatch):
    monkeypatch.setattr(case_routes, "take_daily_generation", lambda *args: False)
    response = generate()
    assert response.status_code == 429 and "4 次" in response.json()["error"]
    assert fake_ai.calls == [] and storage.load_case(7) is None


@pytest.mark.parametrize("reply", [
    "抱歉", "{}", json.dumps({**AI_CASE, "patient_answer": {**ANSWER, "impact_on_life": ""}}), ai.AIError(400)])
def test_unusable_case_is_never_saved(generate, fake_ai, reply):
    fake_ai.reply = reply
    assert generate().status_code >= 500 and storage.load_case(7) is None
    assert case_routes._running == {}


def test_day_changes_at_midnight_in_taiwan():
    assert case_routes.taiwan_date(datetime.fromisoformat("2026-01-01T15:59:59+00:00")) == "2026-01-01"
    assert case_routes.taiwan_date(datetime.fromisoformat("2026-01-01T16:00:00+00:00")) == "2026-01-02"


def test_every_possible_image_exists():
    for role in ("patient", "family", "doctor", "nurse"):
        for gender in ("male", "female"):
            for age in [None, *range(1, 101)]:
                path = case_generator.image_path(role, gender, age).replace("/health_AI_web/", "")
                assert (config.PUBLIC_DIR / path).is_file(), path


def test_only_the_roles_of_that_level_are_difficult(fake_ai):
    fake_ai.reply = json.dumps(AI_CASE)
    for level, difficult in ((1, []), (2, ["patient"]), (3, ["patient", "family"])):
        case = case_generator.generate(level)
        assert [r for r in case_generator.ROLE_NAMES if "可觀測行為" in case[r]["personality"]] == difficult


def test_ai_is_retried_only_when_busy(monkeypatch):
    monkeypatch.setattr(ai.time, "sleep", lambda seconds: None)
    for status, expected in ((429, 4), (503, 4), (400, 1), (None, 1)):
        calls = []

        def fail(messages, **options):
            calls.append(1)
            raise ai.AIError(status)
        monkeypatch.setattr(ai, "chat", fail)
        with pytest.raises(ai.AIError):
            ai.chat_with_retry([], temperature=0, max_tokens=1)
        assert len(calls) == expected
