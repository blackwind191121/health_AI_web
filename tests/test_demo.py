"""體驗模式：不連資料庫、不呼叫 AI，也能從登入走到考核與教師端。"""
import pytest
from fastapi.testclient import TestClient

from app import case_routes, chat_routes, demo, main, security, storage
from app.demo_cases import CASES

ORIGIN = "http://localhost:3000"


@pytest.fixture
def demo_app(monkeypatch, tmp_path):
    monkeypatch.setenv("DEMO_MODE", "on")
    monkeypatch.setenv("PRIVATE_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(demo, "store", demo.Store())
    monkeypatch.setattr(demo, "THINK_SECONDS", (0, 0))
    monkeypatch.setattr(chat_routes, "family_interrupts", lambda training: False)
    demo.install(monkeypatch.setattr)
    for limiter in (security.request_limit, security.login_limit, security.chat_limit, security.generate_limit):
        limiter.reset()
    chat_routes._trainings.clear()
    case_routes._results.clear()


def browser() -> TestClient:
    return TestClient(main.app, base_url=ORIGIN, headers={"Origin": ORIGIN}, raise_server_exceptions=False)


def login(client: TestClient, role: str) -> dict:
    response = client.post("/api3001/auth/demo", json={"role": role})
    assert response.status_code == 200
    return response.json()


def start_case(client: TestClient) -> None:
    client.post("/api/chat/reset", json={})
    data = client.post("/api3001/generate-json-only", json={"idempotency_key": "demo-key-1"}).json()["data"]
    assert "patient_answer" not in data  # 標準答案不會送到瀏覽器


def answer_of(client: TestClient) -> dict:
    """伺服器上的標準答案，測試用來組出回報。"""
    user_id = client.get("/api3001/auth/me").json()["userId"]
    return storage.load_case(user_id)["patient_answer"]


def ask(client: TestClient, text: str, role: str = "patient") -> str:
    return client.post("/api/chat/send", json={"npcRole": role, "text": text}).json()["reply"]


def test_demo_login_is_off_without_demo_mode(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "off")
    with browser() as client:
        assert client.post("/api3001/auth/demo", json={"role": "student"}).status_code == 404
        assert client.get("/api3001/auth/config").json()["demo"] is False


def test_whole_round_from_login_to_teacher(demo_app):
    with browser() as student, browser() as teacher:
        assert student.get("/api3001/auth/config").json()["demo"] is True
        me = login(student, "student")
        assert me["isTeacher"] is False and me["users_level"] == 1
        start_case(student)
        answer = answer_of(student)

        # 病人依問題回答案例裡的事實
        assert f"{answer['severity_1to10']}" in ask(student, "現在痛幾分？")
        assert answer["pain_location"] in ask(student, "哪裡痛？")
        assert answer["descriptors"] in ask(student, "是怎樣的痛？")
        assert answer["aggravating_factors"] in ask(student, "做什麼會更痛？")

        student.post("/api/chat/action", json={"text": "summon_doctor"})
        report = (f"病人{answer['pain_location']}疼痛，{answer['severity_1to10']}分，{answer['descriptors']}，"
                  f"{answer['onset_and_course']}，{answer['aggravating_factors']}會加重，"
                  f"{answer['relieving_factors']}會緩解，{answer['impact_on_life']}。")
        result = student.post("/api/chat/send", json={"npcRole": "doctor", "text": report}).json()
        assert result["examPassed"] is True and result["progressCounted"] is True
        assert student.get("/api3001/auth/me").json()["level_times"] == 2

        # 教師端看得到這位學員與完整紀錄
        assert login(teacher, "teacher")["isTeacher"] is True
        live = teacher.get("/api/teacher/live").json()["items"]
        assert [item["name"] for item in live] == [me["name"]]
        rounds = teacher.get(f"/api/teacher/rounds?student={me['userId']}").json()["items"]
        assert rounds[0]["passed"] is True


def test_incomplete_report_fails_with_missing_items(demo_app):
    with browser() as student:
        login(student, "student")
        start_case(student)
        answer = answer_of(student)
        result = student.post("/api/chat/send", json={"npcRole": "doctor",
                                                      "text": f"病人{answer['pain_location']}痛"}).json()
        assert result["examPassed"] is False
        assert result["examItems"]["location"] == "correct" and result["examItems"]["impact"] == "missing"
        assert student.get("/api3001/auth/me").json()["level_times"] == 0


def test_teacher_course_picks_the_case_topic(demo_app):
    with browser() as teacher, browser() as student:
        login(teacher, "teacher")
        teacher.post("/api/teacher/course", json={"codes": ["headache"]})
        login(student, "student")
        start_case(student)
        headache = next(case for case in CASES if case["topic"] == "頭痛")
        assert answer_of(student)["pain_location"] == headache["patient_answer"]["pain_location"]


def test_each_student_gets_own_account_and_teacher_needs_teacher_role(demo_app):
    with browser() as first, browser() as second:
        assert login(first, "student")["userId"] != login(second, "student")["userId"]
        assert first.get("/api/teacher/live").status_code == 403
        assert first.post("/api3001/auth/demo", json={"role": "admin"}).status_code == 400


def test_family_reply_reports_calmed_tag():
    system = "你現在扮演「家屬・王大明」。\n疼痛部位：右上腹\n疼痛分數（severity_1to10）：7 分"
    assert demo.role_reply(system, "哪裡痛？").startswith("他一直說右上腹很痛")
    assert "<CALMED>true</CALMED>" in demo.role_reply(system, "不好意思讓你擔心了，我會馬上去找醫師")
