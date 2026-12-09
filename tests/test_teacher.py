"""教師端：權限、名下學生、本堂課程、即時狀況與練習紀錄。"""
import pytest

from app import case_routes, chat_routes, progress, security, teachers
from conftest import TOKEN
from test_exam import REPORT, grades

TEACHER_TOKEN = "b" * 64


class FakeRoster:
    """取代 teachers.py 的資料庫函式，資料放在記憶體。"""

    def __init__(self, users):
        self.users = {u["id"]: u for u in users}
        self.owner: dict[int, int] = {}
        self.courses: dict[int, list[str]] = {}

    def roster(self, teacher_id):
        return [self.users[s] for s, t in self.owner.items() if t == teacher_id]

    def has_student(self, teacher_id, student_id):
        return self.owner.get(student_id) == teacher_id

    def find_users(self, query, limit=50):
        return [u | {"teacher_id": self.owner.get(u["id"]),
                     "teacher_name": self.users[self.owner[u["id"]]]["name"] if u["id"] in self.owner else None}
                for u in self.users.values() if query in u["name"] or query in u["email"]]

    def add_student(self, teacher_id, student_id):
        if self.owner.get(student_id, teacher_id) != teacher_id:
            raise teachers.ApiError(409, "這位學生已在其他教師名下")
        self.owner[student_id] = teacher_id

    def remove_student(self, teacher_id, student_id):
        if self.owner.get(student_id) == teacher_id:
            del self.owner[student_id]

    def course_codes(self, teacher_id):
        return self.courses.get(teacher_id, [])

    def set_course(self, teacher_id, codes):
        self.courses[teacher_id] = codes

    def student_course(self, student_id):
        return self.courses.get(self.owner[student_id], []) if student_id in self.owner else None


def person(user_id, name, email):
    return {"id": user_id, "name": name, "email": email, "picture": "", "users_level": 1, "level_times": 0,
            "token_hash": f"hash{user_id}", "training_key": f"key-{user_id}", "login_count": 1, "play_count": 1}


@pytest.fixture
def roster(monkeypatch, user):
    teacher = person(9, "林老師", "teacher@example.invalid")
    other = person(10, "陳老師", "other@example.invalid")
    student2 = person(11, "阿明", "ming@example.invalid")
    sessions = {TOKEN: user, TEACHER_TOKEN: teacher}
    monkeypatch.setattr(security, "find_session", lambda token: sessions.get(token))
    monkeypatch.setenv("TEACHER_EMAILS", "Teacher@example.invalid, other@example.invalid")
    fake = FakeRoster([user, teacher, other, student2])
    for name in ("roster", "has_student", "find_users", "add_student", "remove_student",
                 "course_codes", "set_course", "student_course"):
        monkeypatch.setattr(teachers, name, getattr(fake, name))
    return fake


def as_teacher(client):
    client.cookies.set("health_session", TEACHER_TOKEN)
    return client


def as_student(client):
    client.cookies.set("health_session", TOKEN)
    return client


def test_only_teachers_can_use_the_teacher_pages(client, roster):
    for path in ("/api/teacher/me", "/api/teacher/live", "/api/teacher/users"):
        assert as_student(client).get(path).status_code == 403
        assert as_teacher(client).get(path).status_code == 200
    assert client.get("/teacher.html").status_code == 200


def test_add_and_remove_students(client, roster):
    as_teacher(client)
    found = client.get("/api/teacher/users?q=").json()["items"]
    assert {u["name"] for u in found} == {"測試員", "阿明"}  # 教師不會出現在搜尋結果
    assert client.post("/api/teacher/students/add", json={"studentId": 7}).json()["ok"]
    assert [u["mine"] for u in client.get("/api/teacher/users?q=測試").json()["items"]] == [True]
    assert [s["id"] for s in client.get("/api/teacher/live").json()["items"]] == [7]

    roster.owner[11] = 10  # 已經是別的教師的學生
    assert client.post("/api/teacher/students/add", json={"studentId": 11}).status_code == 409
    assert client.post("/api/teacher/students/add", json={"studentId": 9}).status_code == 400
    assert client.post("/api/teacher/students/add", json={"studentId": "7; DROP"}).status_code == 400

    client.post("/api/teacher/students/remove", json={"studentId": 7})
    assert client.get("/api/teacher/live").json()["items"] == []


def test_cannot_read_records_of_other_students(client, roster, case):
    as_teacher(client)
    assert client.get("/api/teacher/rounds?student=7").status_code == 403
    roster.owner[7] = 10
    assert client.get("/api/teacher/rounds?student=7").status_code == 403


def test_course_topics_decide_the_generated_case(client, roster):
    as_teacher(client)
    assert client.post("/api/teacher/course", json={"codes": ["headache", "nope"]}).status_code == 400
    assert client.post("/api/teacher/course", json={"codes": ["limb_pain", "headache"]}).json()["course"] == ["headache", "limb_pain"]

    # 不在名下：用管理員的設定
    assert case_routes.topic_for(7) is case_routes.current_topic
    roster.owner[7] = 9
    assert {case_routes.topic_for(7)["code"] for _ in range(40)} == {"headache", "limb_pain"}
    client.post("/api/teacher/course", json={"codes": []})
    assert case_routes.topic_for(7)["code"] == "any"


def test_broken_course_lookup_falls_back(monkeypatch):
    def broken(student_id):
        raise RuntimeError("database down")
    monkeypatch.setattr(teachers, "student_course", broken)
    assert case_routes.topic_for(7) is case_routes.current_topic


def test_live_status_and_full_transcript(client, roster, case, fake_ai, monkeypatch):
    roster.owner[7] = 9
    as_teacher(client)
    assert client.get("/api/teacher/live").json()["items"][0]["state"] == "idle"

    as_student(client).post("/api/chat/reset", json={})
    monkeypatch.setattr(chat_routes, "family_interrupts", lambda training: False)
    fake_ai.reply = "右上腹，很痛。"
    client.post("/api/chat/send", json={"npcRole": "patient", "text": "哪裡痛？"})
    client.post("/api/chat/action", json={"text": "summon_doctor"})

    live = as_teacher(client).get("/api/teacher/live").json()["items"][0]
    assert live["state"] == "practicing" and live["turns"] == 1 and live["remainingMs"] > 0
    assert [line["text"] for line in live["recent"]] == ["哪裡痛？", "右上腹，很痛"]

    # 向醫師回報，完成這一回合
    monkeypatch.setattr(progress, "save_result", lambda *args: True)
    fake_ai.reply = lambda messages: grades() if "評分程式" in messages[0]["content"] else "回報得很完整。"
    as_student(client).post("/api/chat/send", json={"npcRole": "doctor", "text": REPORT})
    assert as_teacher(client).get("/api/teacher/live").json()["items"][0]["state"] == "passed"

    rounds = client.get("/api/teacher/rounds?student=7").json()["items"]
    assert len(rounds) == 1 and rounds[0]["passed"] is True and rounds[0]["turns"] == 2
    detail = client.get(f"/api/teacher/round?student=7&round={rounds[0]['round_id']}").json()
    lines = [(line.get("speaker"), line.get("text") or line.get("type")) for line in detail["lines"]]
    assert lines == [("learner", "哪裡痛？"), ("patient", "右上腹，很痛"), (None, "summon_doctor"),
                     ("learner", REPORT), ("doctor", "回報得很完整。")]
    assert [item["status"] for item in detail["round"]["items"]] == ["correct"] * 6
    assert detail["round"]["report"] and detail["round"]["feedback"] == "回報得很完整。"

    # 重新開始是新的一回合，舊的紀錄還在
    as_student(client).post("/api/chat/reset", json={})
    as_student(client).post("/api/chat/send", json={"npcRole": "patient", "text": "還好嗎？"})
    rounds = as_teacher(client).get("/api/teacher/rounds?student=7").json()["items"]
    assert [r["status"] for r in rounds] == ["practicing", "finished"]
    assert client.get("/api/teacher/round?student=7&round=../../x").status_code == 400


def test_login_tells_the_page_who_is_a_teacher(client, roster):
    assert as_teacher(client).get("/api3001/auth/me").json()["isTeacher"] is True
    assert as_student(client).get("/api3001/auth/me").json()["isTeacher"] is False
