"""教師的資料：名下學生、本堂課程的疼痛主題。網址在 teacher_routes.py。"""
from . import db
from .errors import ApiError

# 一位學生只屬於一位教師，所以 student_id 是主鍵
CREATE_STUDENTS = """
    CREATE TABLE IF NOT EXISTS teacher_students (
        student_id INT UNSIGNED NOT NULL PRIMARY KEY,
        teacher_id INT UNSIGNED NOT NULL,
        added_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        KEY teacher (teacher_id)
    ) ENGINE=InnoDB
"""
# 教師選的疼痛主題代碼，用逗號分隔；空字串代表不限
CREATE_COURSES = """
    CREATE TABLE IF NOT EXISTS teacher_courses (
        teacher_id INT UNSIGNED NOT NULL PRIMARY KEY,
        pain_codes VARCHAR(500) NOT NULL DEFAULT '',
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
    ) ENGINE=InnoDB
"""
_ready = False


def _connect(autocommit: bool = True):
    """第一次使用時建立資料表；舊的資料庫不用重新執行 setup-db。"""
    global _ready
    if not _ready:
        with db.connect() as setup:
            db.run(setup, CREATE_STUDENTS)
            db.run(setup, CREATE_COURSES)
        _ready = True
    return db.connect(autocommit)


USER_FIELDS = "u.id, u.name, u.email, u.picture, u.users_level, u.level_times"


def roster(teacher_id: int) -> list[dict]:
    with _connect() as conn:
        return db.run(conn, f"""
            SELECT {USER_FIELDS}, ts.added_at FROM teacher_students ts JOIN users u ON u.id = ts.student_id
             WHERE ts.teacher_id = %s ORDER BY u.name, u.id
        """, (teacher_id,)).fetchall()


def has_student(teacher_id: int, student_id: int) -> bool:
    with _connect() as conn:
        return bool(db.run(conn, "SELECT 1 FROM teacher_students WHERE teacher_id = %s AND student_id = %s",
                           (teacher_id, student_id)).fetchone())


def find_users(query: str, limit: int = 50) -> list[dict]:
    """依名字或 email 找帳號，並附上目前屬於哪位教師。query 空白時列出最近的帳號。"""
    # LIKE 的 % 和 _ 是萬用字元，使用者輸入的要先跳脫
    pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with _connect() as conn:
        return db.run(conn, f"""
            SELECT {USER_FIELDS}, ts.teacher_id, t.name AS teacher_name
              FROM users u
              LEFT JOIN teacher_students ts ON ts.student_id = u.id
              LEFT JOIN users t ON t.id = ts.teacher_id
             WHERE u.name LIKE %s OR u.email LIKE %s
             ORDER BY u.login_time DESC LIMIT %s
        """, (pattern, pattern, limit)).fetchall()


def add_student(teacher_id: int, student_id: int) -> None:
    with _connect(autocommit=False) as conn:
        try:
            conn.begin()
            if not db.run(conn, "SELECT id FROM users WHERE id = %s", (student_id,)).fetchone():
                raise ApiError(404, "找不到這位學生")
            # FOR UPDATE：兩位教師同時加同一位學生，只有一位會成功
            owner = db.run(conn, "SELECT teacher_id FROM teacher_students WHERE student_id = %s FOR UPDATE",
                           (student_id,)).fetchone()
            if owner and owner["teacher_id"] != teacher_id:
                raise ApiError(409, "這位學生已在其他教師名下，請該教師先移除")
            if not owner:
                db.run(conn, "INSERT INTO teacher_students (student_id, teacher_id) VALUES (%s, %s)",
                       (student_id, teacher_id))
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def remove_student(teacher_id: int, student_id: int) -> None:
    with _connect() as conn:
        db.run(conn, "DELETE FROM teacher_students WHERE teacher_id = %s AND student_id = %s", (teacher_id, student_id))


def course_codes(teacher_id: int) -> list[str]:
    with _connect() as conn:
        row = db.run(conn, "SELECT pain_codes FROM teacher_courses WHERE teacher_id = %s", (teacher_id,)).fetchone()
    return [code for code in (row["pain_codes"] if row else "").split(",") if code]


def set_course(teacher_id: int, codes: list[str]) -> None:
    with _connect() as conn:
        db.run(conn, """
            INSERT INTO teacher_courses (teacher_id, pain_codes) VALUES (%s, %s)
            ON DUPLICATE KEY UPDATE pain_codes = VALUES(pain_codes)
        """, (teacher_id, ",".join(codes)))


def student_course(student_id: int) -> list[str] | None:
    """學生的教師選的主題。不在任何教師名下時回傳 None，改用管理員的設定。"""
    with _connect() as conn:
        row = db.run(conn, """
            SELECT COALESCE(c.pain_codes, '') AS pain_codes FROM teacher_students ts
              LEFT JOIN teacher_courses c ON c.teacher_id = ts.teacher_id
             WHERE ts.student_id = %s
        """, (student_id,)).fetchone()
    if not row:
        return None
    return [code for code in row["pain_codes"].split(",") if code]
