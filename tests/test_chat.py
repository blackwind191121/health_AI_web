"""和病人、家屬、護理師的對話，以及家屬插話。"""
import asyncio
import random
import sys
from types import SimpleNamespace

import pytest

import app
from app import ai, chat_routes, roles, storage
from app.chat_routes import Training, calm_family, family_interrupts
from conftest import CASE


@pytest.fixture
def talk(client, case):
    """talk("patient", "哪裡痛？") → 回應。這裡先讓家屬不插話。"""
    client.post("/api/chat/reset", json={})
    chat_routes.training_of(7).quiet_turns = 99

    def send(role, text):
        response = client.post("/api/chat/send", json={"npcRole": role, "text": text})
        assert response.status_code == 200, response.text
        return response.json()
    return send


def test_reset_uses_the_level_and_clears_the_round(client, case, user, fake_ai):
    for level, minutes in ((1, 12), (2, 10), (3, 8)):
        user["users_level"] = level
        body = client.post("/api/chat/reset", json={"durationMs": 99999999}).json()
        assert minutes * 60000 - 2000 < body["remainingMs"] <= minutes * 60000
    client.post("/api/chat/send", json={"npcRole": "nurse", "text": "hi"})
    client.post("/api/chat/action", json={"text": "patient_coma"})
    client.post("/api/chat/reset", json={})
    training = chat_routes.training_of(7)
    assert storage.read_log(7, training.round_id) == [] and not training.coma


def test_patient_gets_facts_personality_and_history(talk, fake_ai):
    fake_ai.reply = "右上腹。"
    talk("patient", "哪裡痛？")
    talk("family", "你好")
    talk("patient", "幾分痛？")
    for text in ("右上腹", "8 分", "深呼吸", "側躺", "噁心", "無法睡覺", "病人個性"):
        assert text in fake_ai.system()
    assert [m["content"] for m in fake_ai.calls[-1][1:]] == ["哪裡痛？", "右上腹", "幾分痛？"]


def test_nurse_never_gets_the_answers(talk, fake_ai):
    fake_ai.reply = "這裡很痛。"
    talk("patient", "哪裡痛？")
    talk("nurse", "我還要問什麼？")
    sent = str(fake_ai.calls[-1])
    assert "護理師個性" in sent
    for field in ("pain_location", "descriptors", "onset_and_course", "impact_on_life"):
        assert CASE["patient_answer"][field] not in sent


def test_difficulty_follows_the_level(talk, user, fake_ai):
    for level, patient, family in ((1, False, False), (2, True, False), (3, True, True)):
        user["users_level"] = level
        talk("patient", "你好")
        assert ("互動難度設定" in fake_ai.system()) is patient
        talk("family", "你好")
        assert ("互動難度設定" in fake_ai.system()) is family
        assert ("噁心" in fake_ai.system()) is not family  # 第 3 級家屬不會主動提供伴隨症狀


def test_family_still_answers_when_the_patient_is_confused(client, talk, fake_ai):
    client.post("/api/chat/action", json={"text": "patient_coma"})
    fake_ai.reply = "今天早上突然開始的。"
    assert talk("family", "他什麼時候開始痛？")["reply"] == "今天早上突然開始的"
    assert "今天早上突然開始" in fake_ai.system() and "意識不清" in fake_ai.system()
    before = len(fake_ai.calls)
    talk("patient", "哪裡痛？")
    assert len(fake_ai.calls) == before + 1
    assert "右上腹" not in str(fake_ai.calls[-1])


def test_ai_failure_uses_a_fixed_line(talk, fake_ai):
    fake_ai.reply = ai.AIError()
    for role in ("patient", "family", "nurse"):
        assert talk(role, "你好")["reply"] == roles.AI_DOWN[role]


def test_local_model_plays_only_the_patient_and_family(talk, fake_ai, monkeypatch):
    calls = []

    def local_chat(messages, temperature, max_tokens):
        calls.append(messages)
        return "本機回答。"
    fake = SimpleNamespace(chat=local_chat)
    monkeypatch.setenv("ROLE_AI", "local")
    monkeypatch.setitem(sys.modules, "app.local_model", fake)
    monkeypatch.setattr(app, "local_model", fake, raising=False)
    assert talk("patient", "你好")["reply"] == talk("family", "你好")["reply"] == "本機回答"
    assert fake_ai.calls == []
    talk("nurse", "你好")
    assert (len(calls), len(fake_ai.calls)) == (2, 1)

    def broken(*args):
        raise RuntimeError("CUDA out of memory")
    fake.chat = broken
    assert talk("patient", "你好")["reply"] == roles.AI_DOWN["patient"]
    assert len(fake_ai.calls) == 1  # 本機壞掉也不會改用要付費的 Azure


def test_bad_requests(client, user, fake_ai):
    def send(role, text):
        return client.post("/api/chat/send", json={"npcRole": role, "text": text}).status_code
    assert send("doctor", "hi") == 409  # 還沒有案例
    assert client.get("/api/case/json").status_code == 404
    storage.save_case(7, CASE)
    assert send("admin", "hi") == 400
    assert send("patient", "  ") == 400
    assert fake_ai.calls == []


def test_two_messages_at_once_are_not_allowed(client, case, fake_ai):
    chat_routes.one_at_a_time.start(7)
    try:
        assert client.post("/api/chat/send", json={"npcRole": "nurse", "text": "hi"}).status_code == 409
    finally:
        chat_routes.one_at_a_time.finish(7)
    assert client.post("/api/chat/send", json={"npcRole": "nurse", "text": "hi"}).status_code == 200


def test_stream_starts_with_the_remaining_time(user):
    async def first_two_events():
        response = await chat_routes.stream(SimpleNamespace(), SimpleNamespace(user_id=7))
        return [await anext(response.body_iterator) for _ in range(2)]
    hello, timer = asyncio.run(first_two_events())
    assert '"hello"' in hello and '"remainingMs"' in timer


# ---------- 家屬插話 ----------

def test_interruption_chances_grow_to_certain(monkeypatch):
    monkeypatch.setattr(random, "random", lambda: 0.99)
    training = Training()
    assert [family_interrupts(training) for _ in range(5)] == [False, False, False, True, False]


def test_reassurance_stops_interruptions_for_three_turns(monkeypatch):
    monkeypatch.setattr(random, "random", lambda: 0.0)
    training = Training()
    calm_family(training)
    assert [family_interrupts(training) for _ in range(4)] == [False, False, False, True]


def test_interruption_speaks_as_family_and_knows_the_conversation(client, case, fake_ai, monkeypatch):
    monkeypatch.setattr(random, "random", lambda: 0.0)
    fake_ai.reply = "王大明：你們快一點好不好？王大明：他很痛。"
    body = client.post("/api/chat/send", json={"npcRole": "patient", "text": "哪裡痛？"}).json()
    assert (body["npcRole"], body["npcName"], body["reason"]) == ("family", "王大明", "family_interrupt")
    assert body["reply"] == "你們快一點好不好？他很痛。"
    assert "學生：哪裡痛？" in fake_ai.calls[0][1]["content"] and "右上腹" not in str(fake_ai.calls)
    body = client.post("/api/chat/send", json={"npcRole": "family", "text": "你好"}).json()
    assert body["reason"] == "standard_reply"  # 直接和家屬說話不算插話


def test_family_is_calmed_by_words_or_by_ai(talk, fake_ai):
    training = chat_routes.training_of(7)
    for text, reply, quiet in [("不好意思，我會馬上去叫醫師", "好", 3),
                               ("請稍等", "好。\n<CALMED>true</CALMED>", 3),
                               ("等一下", "不行！\n<CALMED>false</CALMED>", 0)]:
        training.quiet_turns, fake_ai.reply = 0, reply
        assert "CALMED" not in talk("family", text)["reply"]
        assert training.quiet_turns == quiet


# ---------- 整理 AI 的回答 ----------

def test_patient_replies_keep_correct_answers_and_drop_test_results():
    facts = roles.case_facts(CASE["patient_answer"])
    assert "深呼吸" in roles.clean_patient("深呼吸會更痛。", "做什麼會更痛？", facts)
    assert "血壓" not in roles.clean_patient("我肚子痛。我的血壓是120。", "還好嗎？", facts)


def test_difficult_roles_reveal_symptoms_only_when_asked():
    def reply(question):
        return roles.gate_symptoms("我一直很噁心。", question, "patient", "噁心、冒冷汗")
    assert "噁心" not in reply("還有其他不舒服嗎？")
    assert "噁心" in reply("會不會反胃？")
    assert "噁心" in reply("你會不會想吐？")


def test_difficult_family_knows_symptoms_only_when_asked(talk, user, fake_ai):
    user["users_level"] = 3
    talk("family", "他還有其他不舒服嗎？")
    assert "冒冷汗" not in fake_ai.system()
    talk("family", "他有沒有冒冷汗？")
    assert "冒冷汗" in fake_ai.system()


def test_difficult_patient_does_not_ask_for_the_doctor_every_time(talk, user, fake_ai):
    user["users_level"], fake_ai.reply = 2, "很痛啦。"
    assert ["醫生" in talk("patient", "你好")["reply"] for _ in range(4)] == [True, False, False, True]
