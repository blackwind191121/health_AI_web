"""Google 登入、登出與個人資料。"""
import secrets
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from . import config, db, security
from .errors import ApiError, log_error
from .security import Auth, require_user

router = APIRouter(prefix="/api3001/auth")
SESSION_HOURS = 8


def verify_google(credential: str) -> dict:
    """請 Google 的官方套件驗證簽章、期限，以及憑證是不是發給這個網站。"""
    client_id = config.get("GOOGLE_CLIENT_ID")
    if not client_id:
        raise ValueError("尚未設定 GOOGLE_CLIENT_ID")
    # 家用電腦的時鐘常差幾秒，容許 5 分鐘誤差
    return id_token.verify_oauth2_token(credential, google_requests.Request(), client_id, clock_skew_in_seconds=300)


def public_user(row: dict) -> dict:
    return {
        "userId": int(row["id"]),
        "isTeacher": security.is_teacher(row.get("email", "")),
        "name": row["name"],
        "users_level": row["users_level"],
        "login_count": row["login_count"],
        "play_count": row["play_count"],
        "level_times": row["level_times"],
    }


def open_session(conn, user_id: int) -> tuple[str, dict]:
    """發一個新的登入 token，並讓舊的失效。由呼叫的人 commit。"""
    # FOR UPDATE 會鎖住這個帳號，同時登入兩次也只會留下一個 session
    user = db.run(conn, """
        SELECT id, email, name, users_level, login_count, play_count, level_times FROM users WHERE id = %s FOR UPDATE
    """, (user_id,)).fetchone()
    if not user:
        raise RuntimeError("找不到使用者")
    db.run(conn, "DELETE FROM auth_sessions WHERE user_id = %s OR expires_at <= UTC_TIMESTAMP()", (user_id,))
    token = secrets.token_hex(32)  # 資料庫只存雜湊，外流也無法直接拿來登入
    db.run(conn, """
        INSERT INTO auth_sessions (token_hash, user_id, training_key, expires_at)
        VALUES (%s, %s, %s, DATE_ADD(UTC_TIMESTAMP(), INTERVAL %s HOUR))
    """, (security.hash_token(token), user_id, str(uuid.uuid4()), SESSION_HOURS))
    return token, user


def create_session(identity: dict) -> tuple[str, dict]:
    """找出（或建立）帳號，發一個新的登入 token。全部在同一筆交易裡。"""
    with db.connect(autocommit=False) as conn:
        linked = db.run(conn, "SELECT user_id FROM auth_identities WHERE google_sub = %s", (identity["sub"],)).fetchone()
        if linked:
            user_id = linked["user_id"]
            db.run(conn, "UPDATE users SET login_count = login_count + 1, login_time = NOW() WHERE id = %s", (user_id,))
        else:
            # 只有 email 相同不能證明是本人，舊帳號要由管理員連結
            if db.run(conn, "SELECT id FROM users WHERE email = %s FOR UPDATE", (identity["email"],)).fetchone():
                raise ApiError(409, "既有帳號需要管理員完成身分遷移")
            user_id = db.run(conn, """
                INSERT INTO users (email, name, picture, users_level, login_count, play_count, login_time)
                VALUES (%s, %s, %s, 1, 1, 1, NOW())
            """, (identity["email"], str(identity.get("name") or "")[:100], str(identity.get("picture") or "")[:500])).lastrowid
            db.run(conn, "INSERT INTO auth_identities (google_sub, user_id) VALUES (%s, %s)", (identity["sub"], user_id))

        session = open_session(conn, user_id)
        conn.commit()  # 沒走到這裡就離開 with，MySQL 會自動還原
    return session


def delete_session(token_hash: str) -> None:
    with db.connect() as conn:
        db.run(conn, "DELETE FROM auth_sessions WHERE token_hash = %s", (token_hash,))


def set_session_cookie(response: JSONResponse, token: str) -> None:
    response.set_cookie(security.cookie_name(), token, max_age=SESSION_HOURS * 3600, path="/",
                        httponly=True, secure=config.is_https(), samesite="strict")


@router.get("/config")
def login_config():
    return {"clientId": config.get("GOOGLE_CLIENT_ID"), "demo": config.demo_mode(),
            "classLogin": config.lan_access() and not config.demo_mode()}


@router.post("/google")
def google_login(request: Request, body: dict = Depends(security.read_body)):
    security.login_limit.check(security.client_ip(request))
    credential = body.get("credential")
    try:
        if not isinstance(credential, str) or len(credential) > 8192:
            raise ValueError("憑證格式錯誤")
        identity = verify_google(credential)
        if not identity.get("sub") or not identity.get("email") or identity.get("email_verified") is not True:
            raise ValueError("身分未驗證")
    except Exception as error:
        log_error("login", error)
        raise ApiError(401, "登入驗證失敗") from None
    try:
        token, user = create_session(identity)
    except ApiError:
        raise
    except Exception as error:
        log_error("database", error)
        raise ApiError(503, "登入服務暫時無法使用") from None
    response = JSONResponse({"ok": True, **public_user(user)})
    set_session_cookie(response, token)
    return response


@router.get("/me")
def me(auth: Auth = Depends(require_user)):
    return {"ok": True, **public_user(auth.user)}


@router.post("/logout")
def logout(auth: Auth = Depends(require_user)):
    delete_session(auth.token_hash)
    response = JSONResponse({"ok": True})
    response.delete_cookie(security.cookie_name(), path="/", httponly=True, secure=config.is_https(), samesite="strict")
    return response
