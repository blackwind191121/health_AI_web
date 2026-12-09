"""結算：把考核結果寫入資料庫，通過就更新等級。"""
import json

from . import db
from .rules import next_progress

# 結果資料表沿用舊版的名稱與欄位
CREATE_RESULTS = """
    CREATE TABLE IF NOT EXISTS all_chat0_0 (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        payload LONGTEXT NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
"""
# 每位學員已通過的案例；同一案例只計一次升級
CREATE_PASSED = """
    CREATE TABLE IF NOT EXISTS passed_cases (
        user_id INT UNSIGNED NOT NULL,
        case_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
        passed_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (user_id, case_id)
    ) ENGINE=InnoDB
"""


def save_result(user_id: int, case_id: str, passed: bool, payload: dict) -> bool:
    """回傳這次通過是否計入升級。任何一步失敗都會整筆還原並拋出例外，學員可以重送。"""
    with db.connect(autocommit=False) as conn:
        # CREATE TABLE 會讓 MySQL 自動提交，所以放在交易開始之前
        db.run(conn, CREATE_RESULTS)
        db.run(conn, CREATE_PASSED)
        try:
            conn.begin()
            db.run(conn, "INSERT INTO all_chat0_0 (user_id, payload) VALUES (%s, %s)",
                   (user_id, json.dumps(payload, ensure_ascii=False)))
            counted = passed and _advance(conn, user_id, case_id)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return counted


def _advance(conn, user_id: int, case_id: str) -> bool:
    # FOR UPDATE 先鎖住使用者，同時送出兩次也不會重複計算
    user = db.run(conn, "SELECT users_level, level_times FROM users WHERE id = %s FOR UPDATE", (user_id,)).fetchone()
    if not user or not case_id:
        raise RuntimeError("找不到使用者或案例")
    if db.run(conn, "SELECT 1 FROM passed_cases WHERE user_id = %s AND case_id = %s", (user_id, case_id)).fetchone():
        return False
    db.run(conn, "INSERT INTO passed_cases (user_id, case_id) VALUES (%s, %s)", (user_id, case_id))
    level, times = next_progress(user["users_level"], user["level_times"])
    db.run(conn, "UPDATE users SET users_level = %s, level_times = %s WHERE id = %s", (level, times, user_id))
    return True
