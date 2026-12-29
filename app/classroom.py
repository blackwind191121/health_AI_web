"""教室登入：學生用班級代碼、學號和自己設的密碼登入。

Google 登入不接受 http://192.168.x.x 這種網址，所以教室網路裡的學生改用這種方式。
只有 .env 設定 LAN_ACCESS=on 時才能使用。老師仍在這台電腦用 Google 登入。
"""
import hashlib
import hmac
import re
import secrets

import pymysql
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from . import config, db, login, security, teachers
from .errors import ApiError, log_error
from .security import Auth, require_teacher

router = APIRouter()

CREATE_CODES = """
    CREATE TABLE IF NOT EXISTS class_codes (
        teacher_id INT UNSIGNED NOT NULL PRIMARY KEY,
        code CHAR(6) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE
    ) ENGINE=InnoDB
"""
# 不同老師的班級可以有相同學號。password_hash 空白代表還沒設定，或老師剛重設
CREATE_ACCOUNTS = """
    CREATE TABLE IF NOT EXISTS class_accounts (
        user_id INT UNSIGNED NOT NULL PRIMARY KEY,
        teacher_id INT UNSIGNED NOT NULL,
        student_no VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
        password_hash VARCHAR(200) CHARACTER SET ascii COLLATE ascii_bin NOT NULL DEFAULT '',
        UNIQUE KEY class_student (teacher_id, student_no)
    ) ENGINE=InnoDB
"""
CODE_LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # 不含容易看錯的 I、L、O、0、1
EMAIL_END = "@class.invalid"  # users.email 不能空白；.invalid 是保留網域，不可能是真的信箱
account_limit = security.RateLimiter(10, 15 * 60)  # 每個學號每 15 分鐘最多試 10 次密碼
_ready = False


def enabled() -> bool:
    return config.lan_access() and not config.demo_mode()


def _connect(autocommit: bool = True):
    global _ready
    if not _ready:
        with db.connect() as setup:
            db.run(setup, CREATE_CODES)
            db.run(setup, CREATE_ACCOUNTS)
            db.run(setup, teachers.CREATE_STUDENTS)
        _ready = True
    return db.connect(autocommit)


def student_no_of(email: str) -> str | None:
    """教室帳號的學號；Google 帳號回傳 None。"""
    return email.split(".t")[0].upper() if email.endswith(EMAIL_END) else None


# ---------- 密碼：只存 scrypt 雜湊 ----------

def _scrypt(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1).hex()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt)}"


def check_password(password: str, stored: str) -> bool:
    salt, _, expected = stored.partition("$")
    return bool(expected) and hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)), expected)


# ---------- 學生註冊與登入 ----------

def enter(code: str, student_no: str, password: str, name: str | None) -> tuple[str, dict]:
    """name 是 None 代表登入，有值代表第一次使用。成功時回傳登入 token 和帳號。"""
    with _connect(autocommit=False) as conn:
        found = db.run(conn, "SELECT teacher_id FROM class_codes WHERE code = %s", (code,)).fetchone()
        if not found:
            raise ApiError(401, "班級代碼不對，或老師已經關閉登入")
        teacher_id = found["teacher_id"]
        account_limit.check(f"{teacher_id}:{student_no}")
        account = db.run(conn, """
            SELECT a.user_id, a.password_hash, ts.teacher_id AS current_teacher FROM class_accounts a
              LEFT JOIN teacher_students ts ON ts.student_id = a.user_id
             WHERE a.teacher_id = %s AND a.student_no = %s FOR UPDATE
        """, (teacher_id, student_no)).fetchone()
        if account and account["current_teacher"] != teacher_id:
            raise ApiError(403, "你已不在這個班級，請老師重新加入")

        if name is None:
            if not account or not account["password_hash"]:
                raise ApiError(401, "這個學號還沒設定密碼，請選「第一次使用」")
            if not check_password(password, account["password_hash"]):
                raise ApiError(401, "密碼不對。忘記密碼請找老師重設")
            user_id = account["user_id"]
            db.run(conn, "UPDATE users SET login_count = login_count + 1, login_time = NOW() WHERE id = %s", (user_id,))
        elif account:
            if account["password_hash"]:
                raise ApiError(409, "這個學號已經註冊過，請選「登入」")
            user_id = account["user_id"]  # 老師重設過密碼：沿用原本的帳號和紀錄
            db.run(conn, "UPDATE class_accounts SET password_hash = %s WHERE user_id = %s", (hash_password(password), user_id))
            db.run(conn, "UPDATE users SET login_count = login_count + 1, login_time = NOW() WHERE id = %s", (user_id,))
        else:
            email = f"{student_no.lower()}.t{teacher_id}{EMAIL_END}"
            user_id = db.run(conn, """
                INSERT INTO users (email, name, picture, users_level, login_count, play_count, login_time)
                VALUES (%s, %s, '', 1, 1, 1, NOW())
            """, (email, name)).lastrowid
            db.run(conn, "INSERT INTO class_accounts (user_id, teacher_id, student_no, password_hash) VALUES (%s, %s, %s, %s)",
                   (user_id, teacher_id, student_no, hash_password(password)))
            db.run(conn, "INSERT INTO teacher_students (student_id, teacher_id) VALUES (%s, %s)", (user_id, teacher_id))
        session = login.open_session(conn, user_id)
        conn.commit()
    return session


@router.post("/api3001/auth/class")
def class_login(request: Request, body: dict = Depends(security.read_body)):
    if not enabled():
        raise ApiError(404, "沒有開放教室登入")
    security.login_limit.check(security.client_ip(request))
    code = re.sub(r"[\s-]", "", str(body.get("code") or "")).upper()
    student_no = str(body.get("studentNo") or "").strip().upper()
    password = str(body.get("password") or "")
    name = " ".join(str(body.get("name") or "").split()) if body.get("register") is True else None
    if not re.fullmatch(r"[A-Z0-9]{6}", code):
        raise ApiError(400, "班級代碼是 6 個英文或數字")
    if not re.fullmatch(r"[A-Z0-9-]{1,20}", student_no):
        raise ApiError(400, "學號只能用英文、數字和 -，最多 20 個字")
    if not 6 <= len(password) <= 72:
        raise ApiError(400, "密碼要 6 到 72 個字")
    if name is not None and not 1 <= len(name) <= 50:
        raise ApiError(400, "請填姓名，最多 50 個字")
    try:
        token, user = enter(code, student_no, password, name)
    except ApiError:
        raise
    except pymysql.IntegrityError:  # 同一個學號同時註冊兩次
        raise ApiError(409, "這個學號已經註冊過，請選「登入」") from None
    except Exception as error:
        log_error("database", error)
        raise ApiError(503, "登入服務暫時無法使用") from None
    response = JSONResponse({"ok": True, **login.public_user(user)})
    login.set_session_cookie(response, token)
    return response


# ---------- 教師：班級代碼與重設密碼 ----------

def class_code(teacher_id: int) -> str | None:
    with _connect() as conn:
        row = db.run(conn, "SELECT code FROM class_codes WHERE teacher_id = %s", (teacher_id,)).fetchone()
    return row["code"] if row else None


def new_code(teacher_id: int) -> str:
    code = "".join(secrets.choice(CODE_LETTERS) for _ in range(6))
    with _connect() as conn:
        db.run(conn, "REPLACE INTO class_codes (teacher_id, code) VALUES (%s, %s)", (teacher_id, code))
    return code


def close_class(teacher_id: int) -> None:
    with _connect() as conn:
        db.run(conn, "DELETE FROM class_codes WHERE teacher_id = %s", (teacher_id,))


def clear_password(student_id: int) -> bool:
    """清掉密碼並登出。學生下次用「第一次使用」設定新密碼，練習紀錄不變。"""
    with _connect() as conn:
        found = db.run(conn, "SELECT user_id FROM class_accounts WHERE user_id = %s", (student_id,)).fetchone()
        if found:
            db.run(conn, "UPDATE class_accounts SET password_hash = '' WHERE user_id = %s", (student_id,))
            db.run(conn, "DELETE FROM auth_sessions WHERE user_id = %s", (student_id,))
    return bool(found)


@router.get("/api/teacher/class")
def get_class(auth: Auth = Depends(require_teacher)):
    if not enabled():
        return {"ok": True, "enabled": False, "code": None, "urls": []}
    return {"ok": True, "enabled": True, "code": class_code(auth.user_id), "urls": config.lan_urls()}


@router.post("/api/teacher/class")
def change_class(auth: Auth = Depends(require_teacher)):
    if not enabled():
        raise ApiError(404, "沒有開放教室登入")
    action = auth.body.get("action")
    if action == "new":
        new_code(auth.user_id)
    elif action == "close":
        close_class(auth.user_id)
    else:
        raise ApiError(400, "沒有這個動作")
    return get_class(auth)


@router.post("/api/teacher/students/reset-password")
def reset_password(auth: Auth = Depends(require_teacher)):
    value = str(auth.body.get("studentId") or "")
    if not re.fullmatch(r"\d{1,10}", value) or not teachers.has_student(auth.user_id, int(value)):
        raise ApiError(403, "這位學生不在你的名下")
    if not clear_password(int(value)):
        raise ApiError(400, "這位學生用 Google 登入，沒有密碼可以重設")
    return {"ok": True}
