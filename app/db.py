"""資料庫連線。所有 SQL 都用 %s 佔位，不可以把使用者輸入直接接進 SQL 字串。"""
import ssl

import pymysql
from pymysql.cursors import DictCursor

from . import config

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def server_options() -> dict:
    host = config.get("MYSQL_HOST")
    options = {
        "host": host,
        "port": int(config.get("MYSQL_PORT", "3306")),
        "charset": "utf8mb4",
        "cursorclass": DictCursor,
        "connect_timeout": 5,
    }
    if host not in LOCAL_HOSTS:
        options["ssl"] = ssl.create_default_context()  # 連到別台主機時一定要加密
    return options


def connect(autocommit: bool = True):
    """用法：with db.connect() as conn: ...（離開 with 會自動關閉連線）"""
    for name in ("MYSQL_HOST", "MYSQL_USER", "MYSQL_DATABASE"):
        if not config.get(name):
            raise RuntimeError("資料庫設定不完整")
    return pymysql.connect(
        **server_options(),
        user=config.get("MYSQL_USER"),
        password=config.get("MYSQL_PASSWORD"),
        database=config.get("MYSQL_DATABASE"),
        autocommit=autocommit,
    )


def run(conn, sql: str, args: tuple = ()):
    """執行一句 SQL。回傳的 cursor 可以用 .fetchone()、.fetchall()、.rowcount、.lastrowid。"""
    cursor = conn.cursor()
    cursor.execute(sql, args)
    return cursor
