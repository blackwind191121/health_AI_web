"""教室網路：哪些裝置能連、班級代碼登入、密碼與重設。"""
import pymysql
import pytest
from fastapi.testclient import TestClient

from app import classroom, config, login, main, security, teachers
from conftest import ORIGIN, TOKEN

LAN = "http://192.168.0.172:3000"
STUDENT = {"code": "abc234", "studentNo": "s111", "password": "secret1"}


def device(ip="192.168.0.50", base=LAN, origin=None):
    return TestClient(main.app, base_url=base, headers={"Origin": origin or base}, client=(ip, 5000),
                      raise_server_exceptions=False)


@pytest.fixture
def lan(monkeypatch, user):
    monkeypatch.setenv("LAN_ACCESS", "on")
    monkeypatch.setenv("PORT", "3000")
    for limiter in (security.request_limit, security.login_limit, classroom.account_limit):
        limiter.reset()


@pytest.fixture
def class_db(lan, fake_db):
    fake_db.answers = {"SELECT teacher_id FROM class_codes": [{"teacher_id": 9}],
                       "SELECT id, email, name": [{"id": 7, "email": "s111.t9@class.invalid", "name": "小明", "users_level": 1,
                                                   "login_count": 1, "play_count": 1, "level_times": 0}]}
    return fake_db


def has_account(database, password="secret1", teacher=9):
    stored = classroom.hash_password(password) if password else ""
    database.answers["SELECT a.user_id"] = [{"user_id": 7, "password_hash": stored, "current_teacher": teacher}]


def enter(**changes):
    return device().post("/api3001/auth/class", json=STUDENT | changes)


# ---------- 連線 ----------

def test_lan_is_closed_by_default(client):
    assert device().post("/api3001/auth/logout", json={}).status_code == 403
    assert client.get("/api3001/auth/config").json()["classLogin"] is False
    assert client.post("/api3001/auth/class", json=STUDENT).status_code == 404


def test_only_devices_on_the_same_network_can_connect(lan, monkeypatch):
    for ip, status in (("192.168.0.50", 200), ("10.1.2.3", 200), ("127.0.0.1", 200), ("140.115.50.9", 403), ("8.8.8.8", 403)):
        assert device(ip).get("/login.html").status_code == status
        assert device(ip).get("/api3001/auth/config").status_code == status
    monkeypatch.setenv("LAN_EXTRA", "140.115.50.0/24")
    assert device("140.115.50.9").get("/login.html").status_code == 200


def test_other_websites_still_cannot_send_requests(lan):
    def status(base=LAN, origin=None):
        return device(base=base, origin=origin).post("/api3001/auth/google", json={}).status_code
    assert status() == 401 and status(base=ORIGIN) == 401  # 通過來源檢查，只是憑證不對
    assert status(origin="http://192.168.0.66:3000") == 403  # 同一個教室的另一台電腦
    assert status(origin="https://evil.example") == 403
    assert status(base="http://evil.example:3000") == 403    # 網域指到這台電腦
    assert status(base="http://192.168.0.172:8080") == 403


# ---------- 登入 ----------

def test_first_use_creates_an_account_in_the_class(class_db):
    response = enter(register=True, name=" 小明 ")
    assert response.status_code == 200 and response.json()["isTeacher"] is False
    assert "HttpOnly" in response.headers["set-cookie"]
    for table in ("users", "class_accounts", "teacher_students", "auth_sessions"):
        assert any(sql.startswith(f"INSERT INTO {table}") for sql in class_db.log)
    assert class_db.log[-1] == "COMMIT"


def test_login_needs_the_right_password(class_db):
    assert enter().status_code == 401  # 還沒有這個學號
    has_account(class_db)
    assert enter(password="wrong-one").status_code == 401 and "COMMIT" not in class_db.log
    assert enter().status_code == 200
    assert enter(register=True, name="冒名").status_code == 409


def test_reset_password_lets_the_student_set_a_new_one(class_db):
    has_account(class_db, password="")
    assert enter().status_code == 401
    class_db.log.clear()
    assert enter(register=True, name="小明").status_code == 200
    assert not any(sql.startswith("INSERT INTO users") for sql in class_db.log)  # 沿用原本的帳號


def test_removed_students_and_closed_classes_cannot_login(class_db):
    has_account(class_db, teacher=None)
    assert enter().status_code == 403
    del class_db.answers["SELECT teacher_id FROM class_codes"]
    assert enter().status_code == 401


def test_bad_input_and_password_guessing(class_db):
    for bad in ({"code": "12"}, {"studentNo": "a b"}, {"studentNo": ""}, {"password": "123"}, {"register": True, "name": " "}):
        assert enter(**bad).status_code == 400
    has_account(class_db)
    security.login_limit.reset()
    assert [enter(password="wrong-one").status_code for _ in range(11)] == [401] * 10 + [429]


def test_registering_twice_at_once(class_db, monkeypatch):
    def duplicate(*args):
        raise pymysql.IntegrityError(1062, "Duplicate")
    monkeypatch.setattr(login, "open_session", duplicate)
    assert enter(register=True, name="小明").status_code == 409


def test_passwords_are_stored_as_salted_hashes():
    first, second = classroom.hash_password("secret1"), classroom.hash_password("secret1")
    assert first != second and "secret1" not in first
    assert classroom.check_password("secret1", first) and not classroom.check_password("secret2", first)
    assert not classroom.check_password("", "")


# ---------- 教師 ----------

def test_only_the_teacher_controls_the_class(class_db, user, monkeypatch):
    browser = device()
    browser.cookies.set("health_session", TOKEN)
    assert browser.post("/api/teacher/class", json={"action": "new"}).status_code == 403

    monkeypatch.setenv("TEACHER_EMAILS", user["email"])
    class_db.answers["SELECT code"] = [{"code": "ABC234"}]
    assert browser.post("/api/teacher/class", json={"action": "new"}).json()["code"] == "ABC234"
    assert browser.post("/api/teacher/class", json={"action": "close"}).status_code == 200
    assert browser.post("/api/teacher/class", json={"action": "x"}).status_code == 400

    monkeypatch.setattr(teachers, "has_student", lambda teacher_id, student_id: student_id == 8)
    class_db.answers["SELECT user_id FROM class_accounts"] = [{"user_id": 8}]
    assert browser.post("/api/teacher/students/reset-password", json={"studentId": 5}).status_code == 403
    assert browser.post("/api/teacher/students/reset-password", json={"studentId": 8}).status_code == 200
    assert class_db.log[-1].startswith("DELETE FROM auth_sessions")


def test_student_number_is_shown_instead_of_the_placeholder_email():
    assert classroom.student_no_of("a-111.t9@class.invalid") == "A-111"
    assert classroom.student_no_of("someone@gmail.com") is None
