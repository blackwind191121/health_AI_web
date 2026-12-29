"""登入、權限、來源檢查，以及不洩漏內部資料。"""
import json

import pytest

from app import config, db, login, security
from app.case_routes import public_case
from app.errors import log_error


def send(client, **body):
    return client.post("/api/chat/send", json=body)


@pytest.mark.parametrize("path", [
    "/case/json", "/api/case/json", "/api/chat/user_state", "/api/chat/history", "/api/chat/stream",
    "/api3001/auth/me", "/api3001/generate-status", "/api3001/pain-setting", "/api3001/pain-categories"])
def test_login_is_required(client, path):
    client.cookies.clear()
    assert client.get(path).status_code == 401


@pytest.mark.parametrize("path", [
    "/api/chat/send", "/api/chat/action", "/api/chat/reset", "/api/chat/bind_case",
    "/api3001/generate-json-only", "/api3001/pain-setting", "/api3001/auth/logout"])
def test_login_is_required_for_writes(client, path):
    client.cookies.clear()
    assert client.post(path, json={}).status_code == 401


def test_own_case_is_returned_without_answers(client, case):
    response = client.get("/api/case/json?userId=7")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    for secret in ("右上腹", "絞痛", "patient_answer", "internal-id", "病人個性"):
        assert secret not in response.text


def test_public_case_only_keeps_listed_fields():
    view = public_case({
        "patient": {"ID": "bad", "patient_name": "A", "secret": "bad"}, "patient_answer": "bad",
        "meta": {"case_id": "public", "session_key": "bad"}, "objective": {"vitals": {"spo2_pct": 98, "x": "bad"}},
    })
    assert view["patient"]["patient_name"] == "A" and view["objective"]["vitals"]["spo2_pct"] == 98
    assert "bad" not in json.dumps(view)


@pytest.mark.parametrize("body", [
    {"userId": 8}, {"user_id": 8}, {"id": 8}, {"userId": [7, 8]}, {"caseKey": {"user_id": 8}},
    {"email": "other@example.invalid"}, {"sessionKey": "forged"}])
def test_other_peoples_data_is_denied(client, case, body):
    assert send(client, text="hi", **body).status_code == 403


def test_other_peoples_data_is_denied_in_query_and_header(client, case):
    assert client.get("/api/case/json?userId=8").status_code == 403
    assert client.get("/api/case/json", headers={"x-session-key": "forged"}).status_code == 403


def test_other_websites_cannot_send_requests(client, case):
    attacker = {"Origin": "https://attacker.invalid"}
    assert client.get("/api/case/json", headers=attacker).status_code == 403
    assert client.post("/api/chat/reset", json={}, headers=attacker).status_code == 403
    del client.headers["Origin"]
    assert client.post("/api/chat/reset", json={}).status_code == 403


def test_bad_bodies_are_rejected(client, case):
    def post(data, kind="application/json"):
        return client.post("/api/chat/send", content=data, headers={"Content-Type": kind}).status_code
    assert post("text=hi", "text/plain") == 415
    assert post("{broken") == 400
    assert post("[]") == 400
    assert post("[" * 20000) == 400
    assert post(b"\xff\xfe") == 400
    assert post(json.dumps({"x": "y" * 40000})) == 413
    assert send(client, text="x" * 2001).status_code == 413


@pytest.mark.parametrize("key", ["patient_answer", "fullCase", "db_payload"])
def test_browser_cannot_supply_the_answers(client, case, key):
    assert send(client, text="hi", **{key: {}}).status_code == 400


def test_chat_is_limited_to_20_per_minute_per_account(client, case, fake_ai):
    codes = [send(client, text="hi", npcRole="nurse").status_code for _ in range(21)]
    assert codes == [200] * 20 + [429]


def test_login_is_limited_to_20_attempts(client):
    codes = [client.post("/api3001/auth/google", json={"credential": 1}).status_code for _ in range(21)]
    assert codes == [401] * 20 + [429]


def test_only_administrators_change_the_pain_topic(client, fake_db):
    for google_sub, status in (("learner-sub", 403), ("admin-sub", 200)):
        fake_db.answers = {"SELECT google_sub": [{"google_sub": google_sub}]}
        assert client.post("/api3001/pain-setting", json={"pain_code": "any"}).status_code == status


# ---------- Google 登入 ----------

def google(monkeypatch, **changes):
    identity = {"sub": "sub", "email": "tester@example.invalid", "email_verified": True, **changes}
    monkeypatch.setattr(login, "verify_google", lambda credential: identity)


def test_login_sets_a_protected_cookie(client, fake_db, monkeypatch, user):
    google(monkeypatch)
    fake_db.answers = {"SELECT user_id": [{"user_id": 7}], "SELECT id, email, name": [user]}
    response = client.post("/api3001/auth/google", json={"credential": "ok"})
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
    token = cookie.split("=")[1].split(";")[0]
    assert len(token) == 64 and token not in response.text
    assert fake_db.log[-1] == "COMMIT"


def test_only_returning_users_get_their_login_counted(client, fake_db, monkeypatch, user):
    """舊帳號每次登入加 1，而且在讀出次數之前；新帳號建立時就是 1，不再加。"""
    google(monkeypatch)
    fake_db.answers = {"SELECT user_id": [{"user_id": 7}], "SELECT id, email, name": [user]}
    assert client.post("/api3001/auth/google", json={"credential": "ok"}).status_code == 200
    steps = [i for i, sql in enumerate(fake_db.log) if sql.startswith(("UPDATE users SET login_count", "SELECT id, email"))]
    assert len(steps) == 2 and fake_db.log[steps[0]].startswith("UPDATE")

    fake_db.log.clear()
    fake_db.answers = {"SELECT id, email, name": [user]}
    assert client.post("/api3001/auth/google", json={"credential": "ok"}).status_code == 200
    assert not any(sql.startswith("UPDATE users") for sql in fake_db.log)


def test_unverified_or_invalid_google_accounts_never_reach_the_database(client, fake_db, monkeypatch):
    def invalid(credential):
        raise ValueError("invalid")
    google(monkeypatch, email_verified=False)
    assert client.post("/api3001/auth/google", json={"credential": "x"}).status_code == 401
    monkeypatch.setattr(login, "verify_google", invalid)
    assert client.post("/api3001/auth/google", json={"credential": "x"}).status_code == 401
    assert fake_db.log == []


def test_same_email_is_not_enough_to_claim_an_old_account(client, fake_db, monkeypatch):
    google(monkeypatch)
    fake_db.answers = {"SELECT id FROM users": [{"id": 7}]}
    response = client.post("/api3001/auth/google", json={"credential": "x"})
    assert response.status_code == 409 and "set-cookie" not in response.headers
    assert "COMMIT" not in fake_db.log


def test_logout_deletes_the_session(client, fake_db):
    assert client.post("/api3001/auth/logout", json={}).status_code == 200
    assert fake_db.log == ["DELETE FROM auth_sessions WHERE token_hash = %s"]


# ---------- 錯誤與日誌 ----------

def test_database_failure_denies_access_without_details(client, monkeypatch):
    def broken(token):
        raise RuntimeError("private failure")
    monkeypatch.setattr(security, "find_session", broken)
    response = client.get("/api3001/auth/me")
    assert response.status_code == 503 and "private" not in response.text


def test_unexpected_errors_show_and_log_no_details(client, case, monkeypatch, capfd):
    def broken(user_id):
        raise RuntimeError("private failure")
    monkeypatch.setattr("app.storage.load_case", broken)
    response = client.get("/api/case/json")
    assert response.status_code == 500 and response.json()["error"] == "服務暫時無法使用"
    assert "content-security-policy" in response.headers
    output = "".join(capfd.readouterr())
    assert "RuntimeError" in output and "private" not in output


def test_logs_keep_the_error_code_only(capfd):
    log_error("database", RuntimeError(1045, "private"))
    entry = json.loads(capfd.readouterr().err)
    assert entry["code"] == 1045 and "private" not in str(entry)


# ---------- 公開的檔案與設定 ----------

def test_only_listed_files_are_public(client):
    for path in ["/", "/login.html", "/js/login.js", "/health", "/health_AI_web/NPC_image/female_patient40-50.png"]:
        assert client.get(path).status_code == 200, path
    for path in ["/app/main.py", "/manage.py", "/.env", "/.env.example", "/app/schema.sql", "/docs", "/openapi.json",
                 "/js/%2e%2e/%2e%2e/manage.py", "/js/..%5c..%5cmanage.py", "/js/"]:
        assert client.get(path).status_code == 404, path


def test_public_address_must_be_https_or_local(monkeypatch):
    for bad in ["http://example.com", "ftp://localhost", "example.com"]:
        monkeypatch.setenv("PUBLIC_ORIGIN", bad)
        with pytest.raises(RuntimeError):
            config.public_origin()
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://example.com/")
    assert config.public_origin() == "https://example.com"
    assert security.cookie_name().startswith("__Host-")


def test_private_folder_cannot_be_inside_the_project(monkeypatch):
    monkeypatch.setenv("PRIVATE_DATA_DIR", str(config.PUBLIC_DIR / "data"))
    with pytest.raises(RuntimeError):
        config.private_dir()


def test_remote_database_connections_are_encrypted(monkeypatch):
    assert "ssl" not in db.server_options()
    monkeypatch.setenv("MYSQL_HOST", "db.example.com")
    assert db.server_options()["ssl"].check_hostname
