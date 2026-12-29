"""每個請求都要經過的檢查：來源、次數限制、登入狀態，以及「只能看自己的資料」。"""
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass, field

from fastapi import Depends, Request

from . import config, db
from .errors import ApiError, log_error

MAX_BODY_BYTES = 32 * 1024
MAX_TEXT_LENGTH = 2000


# ---------- 安全標頭：告訴瀏覽器只能載入哪些來源 ----------

def security_headers() -> dict:
    policy = [
        "default-src 'self'", "base-uri 'self'", "form-action 'self'",
        "frame-ancestors 'self'", "object-src 'none'",
        "font-src 'self' https: data:",
        "img-src 'self' data: https://lh3.googleusercontent.com",
        "script-src 'self' 'unsafe-inline' https://accounts.google.com",
        "script-src-attr 'unsafe-inline'",
        "style-src 'self' https: 'unsafe-inline'",
        "frame-src 'self' https://accounts.google.com",
        "connect-src 'self' https://accounts.google.com",
    ]
    headers = {
        "Cross-Origin-Opener-Policy": "same-origin-allow-popups",  # Google 登入視窗需要
        "Cross-Origin-Resource-Policy": "same-site",
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "SAMEORIGIN",
    }
    if config.is_https():
        policy.append("upgrade-insecure-requests")
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    headers["Content-Security-Policy"] = ";".join(policy)
    return headers


# ---------- 次數限制 ----------

class RateLimiter:
    """同一個 key 在 seconds 秒內最多 limit 次。記在記憶體裡，重新啟動就歸零。"""

    def __init__(self, limit: int, seconds: int):
        self.limit = limit
        self.seconds = seconds
        self._counts: dict[str, tuple[float, int]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._counts) > 10_000:  # 清掉過期的，避免越存越多
                self._counts = {k: v for k, v in self._counts.items() if now - v[0] < self.seconds}
            started, count = self._counts.get(key, (now, 0))
            if now - started >= self.seconds:
                started, count = now, 0
            self._counts[key] = (started, count + 1)
        if count + 1 > self.limit:
            raise ApiError(429, "操作太頻繁，請稍後再試")

    def reset(self) -> None:
        self._counts.clear()


request_limit = RateLimiter(120, 60)       # 每個 IP 每分鐘
login_limit = RateLimiter(20, 15 * 60)     # 每個 IP 每 15 分鐘
chat_limit = RateLimiter(20, 60)           # 每個帳號每分鐘（對話與動作）
generate_limit = RateLimiter(20, 60)       # 每個帳號每分鐘（生成案例）


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def check_client(request: Request) -> None:
    """開放教室網路時，只接受允許網段的裝置；就算路由器誤開連接埠，外面的人也進不來。"""
    if config.lan_access() and not config.in_lan(client_ip(request)):
        raise ApiError(403, "只開放教室網路使用")


def allowed_origin(request: Request, origin: str | None) -> bool:
    """請求要來自 PUBLIC_ORIGIN。開放教室網路時，也接受「用這台電腦的 IP 開啟的本網站」。"""
    if origin == config.public_origin():
        return True
    host = request.headers.get("host", "")  # 瀏覽器填的，別的網站無法偽造
    return (config.lan_access() and origin == f"http://{host}"
            and host.endswith(f":{config.get('PORT', '3000')}") and config.in_lan(host.rpartition(":")[0]))


def check_request(request: Request) -> None:
    """登入之前就能做的檢查。別的網站不能借使用者的瀏覽器來操作這裡。"""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD"):
        if not allowed_origin(request, origin):
            raise ApiError(403, "不接受這個來源的請求")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise ApiError(415, "只接受 JSON")
    elif origin and not allowed_origin(request, origin):
        raise ApiError(403, "不接受這個來源的請求")
    # 登入、生成與對話分開計算
    group = "generator" if request.url.path.startswith("/api3001/") else "chat"
    request_limit.check(f"{group}:{client_ip(request)}")


# ---------- 讀取請求內容 ----------

async def read_body(request: Request) -> dict:
    if request.method in ("GET", "HEAD"):
        return {}
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_BODY_BYTES:
            raise ApiError(413, "內容太大")
    try:
        body = json.loads(raw or b"{}")
    except (ValueError, RecursionError):
        raise ApiError(400, "JSON 格式錯誤") from None
    if not isinstance(body, dict):
        raise ApiError(400, "JSON 格式錯誤")
    return body


# ---------- 登入狀態 ----------

@dataclass
class Auth:
    """通過檢查的使用者。user_id 一律用這裡的，不使用瀏覽器傳來的值。"""
    user_id: int
    email: str
    training_key: str
    token_hash: str
    user: dict
    body: dict = field(default_factory=dict)


def cookie_name() -> str:
    return "__Host-health_session" if config.is_https() else "health_session"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def find_session(token: str) -> dict | None:
    with db.connect() as conn:
        return db.run(conn, """
            SELECT s.token_hash, s.training_key, u.id, u.email, u.name, u.users_level,
                   u.login_count, u.play_count, u.level_times
              FROM auth_sessions s JOIN users u ON u.id = s.user_id
             WHERE s.token_hash = %s AND s.expires_at > UTC_TIMESTAMP()
        """, (hash_token(token),)).fetchone()


def owns(auth: Auth, values) -> bool:
    """瀏覽器若有附上身分資料，必須和登入的人相同。"""
    if not isinstance(values, dict):
        return True
    for key in ("userId", "user_id", "id"):
        value = values.get(key)
        if value is not None and str(value) != str(auth.user_id):
            return False
    email = values.get("email")
    if email is not None and str(email).lower() != auth.email.lower():
        return False
    session_key = values.get("sessionKey")
    return session_key is None or session_key == auth.training_key


def require_user(request: Request, body: dict = Depends(read_body)) -> Auth:
    """需要登入的網址都加上 Depends(require_user)。"""
    token = request.cookies.get(cookie_name(), "")
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ApiError(401, "請先登入")
    try:
        row = find_session(token)
    except Exception as error:
        log_error("database", error)
        raise ApiError(503, "驗證服務暫時無法使用") from None
    if not row:
        raise ApiError(401, "登入已失效")

    auth = Auth(int(row["id"]), row["email"], row["training_key"], row["token_hash"], row, body)
    header_key = request.headers.get("x-session-key")
    sources = (body, body.get("caseKey"), dict(request.query_params))
    if not all(owns(auth, source) for source in sources) or header_key not in (None, "", auth.training_key):
        raise ApiError(403, "無權存取此資料")
    if isinstance(body.get("text"), str) and len(body["text"]) > MAX_TEXT_LENGTH:
        raise ApiError(413, "訊息長度超過限制")
    # 標準答案只能來自伺服器，不接受瀏覽器上傳
    if any(key in body for key in ("patient_answer", "fullCase", "db_payload")):
        raise ApiError(400, "禁止提交伺服器管理的案例內容")
    last_seen[auth.user_id] = time.time()
    return auth


# ---------- 教師 ----------

last_seen: dict[int, float] = {}  # user_id → 最後一次操作的時間，教師端用來顯示誰在線上


def is_teacher(email: str) -> bool:
    """.env 的 TEACHER_EMAILS 列出的 Google 帳號就是教師。email 已經由 Google 驗證過。"""
    teachers = {item.strip().lower() for item in config.get("TEACHER_EMAILS").split(",") if item.strip()}
    return email.strip().lower() in teachers


def require_teacher(auth: Auth = Depends(require_user)) -> Auth:
    """教師端的網址都加上 Depends(require_teacher)。"""
    if not is_teacher(auth.email):
        raise ApiError(403, "需要教師權限")
    return auth


# ---------- 同一個帳號一次只處理一個請求 ----------

class OneAtATime:
    def __init__(self):
        self._busy: set[int] = set()
        self._lock = threading.Lock()

    def start(self, user_id: int) -> None:
        with self._lock:
            if user_id in self._busy:
                raise ApiError(409, "請等待目前請求完成")
            self._busy.add(user_id)

    def finish(self, user_id: int) -> None:
        with self._lock:
            self._busy.discard(user_id)
