"""體驗模式：不需要 Google 登入、MySQL、Azure 或顯示卡，就能走完一整回合訓練。

只替換最底層的三件事，其餘流程（案例檢查、生命徵象、角色規則、考核、升級、教師端）都和正式版相同：
- 登入：按「以學員／教師身分體驗」就建立一個暫時帳號
- 資料庫：帳號、名下學生、升級進度存在記憶體，關掉網站就消失
- AI：依問題的關鍵字，從案例事實組出角色的回答；評分沿用初評的關鍵字比對

開啟方式：python manage.py demo。正式網站不要設定 DEMO_MODE。
"""
import json
import random
import re
import secrets
import threading
import time
import uuid

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from . import ai, case_routes, config, login, progress, roles, security, teachers
from .demo_cases import CASES
from .errors import ApiError
from .rules import next_progress

router = APIRouter(prefix="/api3001/auth")

TEACHER_EMAIL = "demo-teacher@demo.invalid"
MAX_USERS = 500  # 公開展示時避免記憶體一直變大
THINK_SECONDS = (0.3, 0.8)  # 角色回答前稍微停一下，比較像真的在想；測試設為 (0, 0)
SESSION_HOURS = login.SESSION_HOURS


# ---------- 記憶體資料（取代 MySQL） ----------

class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.users: dict[int, dict] = {}
        self.sessions: dict[str, tuple[int, str, float]] = {}  # token 雜湊 → (user_id, training_key, 到期時間)
        self.owner: dict[int, int] = {}      # 學生 → 教師
        self.courses: dict[int, list] = {}   # 教師 → 疼痛主題代碼
        self.passed: set[tuple[int, str]] = set()
        self.next_id = 1
        self.teacher_id = self._add_user("示範教師", TEACHER_EMAIL)

    def _add_user(self, name: str, email: str) -> int:
        user_id, self.next_id = self.next_id, self.next_id + 1
        self.users[user_id] = {"id": user_id, "email": email, "name": name, "picture": "", "users_level": 1,
                               "login_count": 1, "play_count": 0, "level_times": 0, "login_time": time.time()}
        return user_id

    def login(self, role: str) -> tuple[str, dict]:
        """學員每次都建立新帳號（每位訪客各自的進度）；教師共用一個，名下是所有體驗學員。"""
        with self.lock:
            if role == "teacher":
                user_id = self.teacher_id
            else:
                if len(self.users) >= MAX_USERS:
                    raise ApiError(503, "體驗人數已滿，請稍後再試")
                user_id = self._add_user(f"體驗學員 {self.next_id - 1:03d}", f"demo-student-{self.next_id}@demo.invalid")
                self.owner[user_id] = self.teacher_id
            token = secrets.token_hex(32)
            self.sessions[security.hash_token(token)] = (user_id, str(uuid.uuid4()), time.time() + SESSION_HOURS * 3600)
            return token, dict(self.users[user_id])

    def find_session(self, token: str) -> dict | None:
        with self.lock:
            found = self.sessions.get(security.hash_token(token))
            if not found or found[2] < time.time():
                return None
            user_id, training_key, _ = found
            return {**self.users[user_id], "token_hash": security.hash_token(token), "training_key": training_key}

    def delete_session(self, token_hash: str) -> None:
        with self.lock:
            self.sessions.pop(token_hash, None)

    def use_generation(self, user_id: int) -> bool:
        with self.lock:
            self.users[user_id]["play_count"] += 1
        return True  # 體驗模式不限次數，反正不花 AI 費用

    def save_result(self, user_id: int, case_id: str, passed: bool, payload: dict) -> bool:
        with self.lock:
            if not passed or (user_id, case_id) in self.passed:
                return False
            self.passed.add((user_id, case_id))
            user = self.users[user_id]
            user["users_level"], user["level_times"] = next_progress(user["users_level"], user["level_times"])
            return True

    # 教師端
    def _row(self, user_id: int) -> dict:
        user = self.users[user_id]
        return {key: user[key] for key in ("id", "name", "email", "picture", "users_level", "level_times")}

    def roster(self, teacher_id: int) -> list[dict]:
        with self.lock:
            return [self._row(s) | {"added_at": None} for s, t in self.owner.items() if t == teacher_id]

    def has_student(self, teacher_id: int, student_id: int) -> bool:
        return self.owner.get(student_id) == teacher_id

    def find_users(self, query: str, limit: int = 50) -> list[dict]:
        with self.lock:
            rows = [self._row(u) | {"teacher_id": self.owner.get(u),
                                    "teacher_name": self.users[self.owner[u]]["name"] if u in self.owner else None}
                    for u in self.users if u != self.teacher_id
                    and (query in self.users[u]["name"] or query in self.users[u]["email"])]
        return rows[::-1][:limit]

    def add_student(self, teacher_id: int, student_id: int) -> None:
        with self.lock:
            if student_id not in self.users:
                raise ApiError(404, "找不到這位學生")
            if self.owner.get(student_id, teacher_id) != teacher_id:
                raise ApiError(409, "這位學生已在其他教師名下，請該教師先移除")
            self.owner[student_id] = teacher_id

    def remove_student(self, teacher_id: int, student_id: int) -> None:
        with self.lock:
            if self.owner.get(student_id) == teacher_id:
                del self.owner[student_id]

    def course_codes(self, teacher_id: int) -> list[str]:
        return list(self.courses.get(teacher_id, []))

    def set_course(self, teacher_id: int, codes: list[str]) -> None:
        self.courses[teacher_id] = list(codes)

    def student_course(self, student_id: int) -> list[str] | None:
        teacher_id = self.owner.get(student_id)
        return None if teacher_id is None else self.course_codes(teacher_id)


store = Store()


# ---------- 預寫的 AI（取代 Azure 與本機模型） ----------

FACT_LABELS = {
    "chief": "主訴", "location": "疼痛部位", "severity": r"疼痛分數（severity_1to10）", "desc": "性質／描述",
    "onset": r"起始與持續時間（onset_and_course）", "aggr": "什麼情況會更痛", "relief": "什麼情況會緩解",
    "impact": "對生活的影響", "symptoms": "伴隨症狀",
}
# 依序比對學員的問題；越前面越優先
QUESTIONS = [
    ("severity", r"幾分|分數|多痛|程度|0\s*(到|-|~)\s*10|零到十|嚴重"),
    ("factors", r"(更痛|加重|加劇|惡化|誘發).*(緩解|好一點|舒服|減輕)|(緩解|好一點|舒服|減輕).*(更痛|加重|加劇|惡化)"),
    ("aggr", r"更痛|加重|加劇|惡化|誘發"),
    ("relief", r"緩解|好一點|舒服一點|減輕|比較不痛|改善"),
    ("location", r"哪裡|哪邊|部位|位置|哪個地方"),
    ("onset", r"多久|什麼時候|何時|開始|持續|多長"),
    ("impact", r"影響|睡|工作|生活|走路|日常|下床"),
    ("desc", r"怎樣的痛|什麼樣|怎麼痛|形容|感覺|性質|刺痛|悶痛|絞痛|抽痛|像"),
    ("symptoms", r"其他|還有|症狀|噁心|吐|冷汗|發燒|頭暈|怕光|紅腫"),
]
PATIENT_LINES = {
    "severity": "大概{severity}吧，真的很痛。", "location": "就是{location}這裡，很痛。", "onset": "{onset}。",
    "aggr": "{aggr}的時候會更痛。", "relief": "{relief}會比較好一點。",
    "factors": "{aggr}的時候會更痛，{relief}會比較好一點。", "impact": "{impact}。",
    "desc": "感覺是{desc}。", "symptoms": "還有{symptoms}。", "other": "我{chief}，可以幫幫我嗎？",
}
FAMILY_LINES = {
    "severity": "他剛剛說大概{severity}。", "location": "他一直說{location}很痛。", "onset": "他說是{onset}。",
    "aggr": "他{aggr}的時候會更痛。", "relief": "{relief}好像會好一點。",
    "factors": "他{aggr}的時候會更痛，{relief}好像會好一點。", "impact": "他{impact}。",
    "desc": "他說是{desc}。", "symptoms": "他還有{symptoms}。", "other": "他{chief}，我真的很擔心。",
}
INTERRUPTIONS = ["不好意思，他一直喊痛，醫生什麼時候會來？", "你們問這麼多，可以先幫他止痛嗎？",
                 "我想知道現在到底是什麼狀況？", "他平常不會這樣，我真的很擔心。"]
CONFUSED = ["今天的雲是綠色的…我要回家餵貓。", "阿嬤說晚餐要吃地瓜…你有看到我的鑰匙嗎？",
            "火車開走了…那個紅色的…紅色的…", "小時候的學校…下雨了，傘呢？"]


def facts_from(system: str) -> dict:
    facts = {}
    for key, label in FACT_LABELS.items():
        match = re.search(rf"^{label}：(.*)$", system, re.M)
        facts[key] = match.group(1).strip() if match else ""
    return facts


def question_kind(text: str) -> str:
    return next((kind for kind, words in QUESTIONS if re.search(words, text)), "other")


def role_reply(system: str, question: str) -> str:
    facts = facts_from(system)
    kind = question_kind(question)
    family = "扮演「家屬" in system
    if kind == "symptoms" and not facts["symptoms"]:  # 難溝通的家屬還沒被問對，拿不到伴隨症狀
        kind = "other"
    reply = (FAMILY_LINES if family else PATIENT_LINES)[kind].format(**facts)
    if family:
        reply += f"\n<CALMED>{'true' if roles.is_reassuring(question) else 'false'}</CALMED>"
    return reply


def demo_case(request: str) -> str:
    topic = re.search(r"大類\*\*為：「(.+?)」", request)
    matches = [case for case in CASES if topic and case["topic"] == topic.group(1)]
    case = dict(random.choice(matches or CASES))
    case.pop("topic")
    return json.dumps(case, ensure_ascii=False)


SCORE = r"(\d+|[零一二兩三四五六七八九十]+)\s*分(?!鐘)"


def grade(data: dict) -> str:
    """沿用初評：關鍵字相符就是 correct，提到了但不符是 incorrect，沒提到是 missing。"""
    report, result = data["學員回報"], {}
    for key, check in data["初評"].items():
        status, evidence = check["status"], []
        if status == "match":
            if key == "severity":
                found = re.search(SCORE, report)
                evidence = [found.group()] if found else []
            else:
                evidence = [str(v) for v in data["標準答案"][key].values() if str(v) in report][:1]
            status = "correct" if evidence else "incorrect"
        elif status == "mentioned":
            status = "incorrect"
        result[key] = {"status": status, "evidence": evidence}
    return json.dumps(result, ensure_ascii=False)


def chat(messages: list[dict], temperature: float = 0, max_tokens: int = 0, timeout: float | None = None) -> str:
    system, last = messages[0]["content"], messages[-1]["content"]
    if "請幫我生成完整 NPC 教案" in last:
        return demo_case(last)
    if "評分程式" in system:
        return grade(json.loads(last))
    if "忍不住插嘴" in system:
        return random.choice(INTERRUPTIONS)
    if "意識混亂" in system:
        return random.choice(CONFUSED)
    if "臨床考官" in system or "護理師】前輩" in system:
        return ""  # 回饋與護理師前輩改用程式內建的固定提示
    return role_reply(system, last)


def role_chat(messages: list[dict], temperature: float = 0, max_tokens: int = 0) -> str:
    time.sleep(random.uniform(*THINK_SECONDS))
    return chat(messages)


# ---------- 登入 ----------

@router.post("/demo")
def demo_login(request: Request, body: dict = Depends(security.read_body)):
    if not config.demo_mode():
        raise ApiError(404, "找不到")
    security.login_limit.check(security.client_ip(request))
    role = body.get("role")
    if role not in ("student", "teacher"):
        raise ApiError(400, "身分只能是 student 或 teacher")
    token, user = store.login(role)
    response = JSONResponse({"ok": True, **login.public_user(user)})
    login.set_session_cookie(response, token)
    return response


def install(patch=setattr) -> None:
    """把正式版的資料庫與 AI 換成體驗版。測試時傳入 monkeypatch.setattr，結束後會自動還原。"""
    if not config.demo_mode():
        raise RuntimeError("沒有開啟 DEMO_MODE")
    for module, name, value in [
        (security, "find_session", store.find_session),
        (security, "is_teacher", lambda email: email.strip().lower() == TEACHER_EMAIL),
        (login, "delete_session", store.delete_session),
        (case_routes, "use_generation", store.use_generation),
        (case_routes, "is_admin", lambda user_id: False),
        (progress, "save_result", store.save_result),
        (ai, "chat", chat),
        (ai, "role_chat", role_chat),
        *[(teachers, name, getattr(store, name)) for name in
          ("roster", "has_student", "find_users", "add_student", "remove_student",
           "course_codes", "set_course", "student_course")],
    ]:
        patch(module, name, value)
