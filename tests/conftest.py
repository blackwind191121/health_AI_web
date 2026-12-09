"""測試共用的準備工作。測試不會連到真正的資料庫、Google 或 Azure。"""
import copy
import os
import tempfile

# 一定要在 import app 之前設定；這些值會蓋過 .env
os.environ.update({
    "PUBLIC_ORIGIN": "http://localhost:3000", "GOOGLE_CLIENT_ID": "test-client", "ADMIN_GOOGLE_SUBS": "admin-sub",
    "MYSQL_HOST": "127.0.0.1", "MYSQL_PORT": "1", "MYSQL_USER": "test", "MYSQL_PASSWORD": "test", "MYSQL_DATABASE": "test",
    "AZURE_OPENAI_ENDPOINT": "http://127.0.0.1:1/openai/deployments/x/chat/completions", "AZURE_OPENAI_KEY": "test",
    "ROLE_AI": "azure", "SEMANTIC_CHECK": "off",
    "PRIVATE_DATA_DIR": os.path.join(tempfile.gettempdir(), "health-training-tests"),
})

import pytest
from fastapi.testclient import TestClient

from app import ai, case_routes, chat_routes, db, main, security, storage

ORIGIN = "http://localhost:3000"
TOKEN = "a" * 64

ANSWER = {
    "chief_complaint": "突然肚子痛", "pain_location": "右上腹", "severity_1to10": 8, "descriptors": "絞痛",
    "onset_and_course": "今天早上突然開始", "associated_symptoms": "噁心、冒冷汗", "aggravating_factors": "深呼吸",
    "relieving_factors": "側躺", "impact_on_life": "無法睡覺", "patient_request": "止痛", "family_request": "快處理",
    "current_status": "急性疼痛", "patient_expectation": "緩解", "family_expectation": "緩解", "presumed_cause": "飲食",
}
CASE = {
    "meta": {"case_id": "case-a", "user_id": 7},
    "patient": {"patient_name": "王小美", "personality": "病人個性", "ID": "internal-id"},
    "family": {"family_name": "王大明", "personality": "家屬個性"},
    "nurse": {"nurse_name": "陳怡君", "personality": "護理師個性"},
    "doctor": {"doctor_name": "李志明", "personality": "醫師個性"},
    "patient_answer": ANSWER, "objective": {"vitals": {"spo2_pct": 98}},
}


class FakeAI:
    """假的 AI：記下收到的訊息，並回傳 reply（可以是文字、例外，或接收訊息的函式）。"""

    def __init__(self):
        self.reply = "好的。"
        self.calls = []

    def chat(self, messages, **options):
        self.calls.append(messages)
        reply = self.reply(messages) if callable(self.reply) else self.reply
        if isinstance(reply, Exception):
            raise reply
        return reply

    def system(self, index=-1) -> str:
        return self.calls[index][0]["content"]


@pytest.fixture
def fake_ai(monkeypatch):
    fake = FakeAI()
    monkeypatch.setattr(ai, "chat", fake.chat)
    return fake


@pytest.fixture
def user(monkeypatch, tmp_path):
    """已登入的學員。測試可以直接改 user["users_level"]。"""
    row = {"token_hash": "hash", "training_key": "server-key", "id": 7, "email": "tester@example.invalid",
           "name": "測試員", "users_level": 1, "login_count": 1, "play_count": 1, "level_times": 0}
    monkeypatch.setattr(security, "find_session", lambda token: row if token == TOKEN else None)
    monkeypatch.setenv("PRIVATE_DATA_DIR", str(tmp_path))
    return row


@pytest.fixture
def client(user):
    for limiter in (security.request_limit, security.login_limit, security.chat_limit, security.generate_limit):
        limiter.reset()
    chat_routes._trainings.clear()
    case_routes._results.clear()
    with TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}, raise_server_exceptions=False) as test_client:
        test_client.cookies.set("health_session", TOKEN)
        yield test_client


@pytest.fixture
def case(user):
    storage.save_case(7, copy.deepcopy(CASE))
    return CASE


class FakeDB:
    """假的資料庫：answers 是 {SQL 開頭: 查到的資料列}，執行過的 SQL 記在 log。"""

    def __init__(self):
        self.answers, self.fail_on, self.log = {}, None, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def begin(self):
        self.log.append("BEGIN")

    def commit(self):
        self.log.append("COMMIT")

    def rollback(self):
        self.log.append("ROLLBACK")

    def cursor(self):
        return FakeCursor(self)


class FakeCursor:
    rowcount, lastrowid = 1, 7

    def __init__(self, database):
        self.db, self.sql = database, ""

    def execute(self, sql, args=()):
        self.sql = " ".join(sql.split())
        self.db.log.append(self.sql)
        if self.db.fail_on and self.sql.startswith(self.db.fail_on):
            raise RuntimeError("private database failure")

    def fetchall(self):
        return next((rows for start, rows in self.db.answers.items() if self.sql.startswith(start)), [])

    def fetchone(self):
        rows = self.fetchall()
        return rows[0] if rows else None


@pytest.fixture
def fake_db(monkeypatch):
    database = FakeDB()
    monkeypatch.setattr(db, "connect", lambda autocommit=True: database)
    return database
