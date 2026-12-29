"""設定與啟動。

    python manage.py setup          建立 .env（不會覆寫）
    python manage.py setup-db       建立資料庫、網站專用帳號與資料表（可重複執行，不會刪資料）
    python manage.py setup-models   下載在自己電腦跑的兩個模型（約 10 GB）
    python manage.py check-models   用考題檢查語意小模型，並讓語言模型說一句話
    python manage.py detect-ai      找出這台電腦可用的語言模型，並測試 .env 設定的 AI 服務
    python manage.py start          檢查設定並啟動網站
    python manage.py demo           體驗模式：不需要 Google、MySQL、Azure 或顯示卡
    python manage.py demo-lan       體驗模式，並開放同一個網路的裝置連線
"""
import getpass
import json
import re
import secrets
import socket
import sys
import time

import pymysql
import uvicorn

from app import ai, config, db, detect

REQUIRED = ["GOOGLE_CLIENT_ID", "MYSQL_HOST", "MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD"]


def stop(message: str) -> None:
    sys.exit(f"無法繼續：{message}")


def setup() -> None:
    text = (config.ROOT / ".env.example").read_text(encoding="utf-8")
    text = re.sub(r"^MYSQL_PASSWORD=.*$", f"MYSQL_PASSWORD=Aa1-{secrets.token_urlsafe(24)}", text, flags=re.M)
    try:
        with open(config.ROOT / ".env", "x", encoding="utf-8") as file:  # x：檔案已存在就失敗，不會蓋掉
            file.write(text)
    except FileExistsError:
        print(".env 已存在，沒有變更。")
        return
    print("已建立 .env，並產生資料庫密碼。\n"
          "下一步：填入 GOOGLE_CLIENT_ID 與 AI 服務的設定，再執行 python manage.py setup-db\n")
    found, _ = detect.scan(check_cuda=False)
    print("\n".join(detect.advice(found)))


def setup_db() -> None:
    names = ("MYSQL_HOST", "MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD")
    if not all(config.get(name) for name in names):
        stop("請先執行 python manage.py setup 建立 .env")
    database, user, password = (config.get(name) for name in names[1:])
    if user.lower() == "root":
        stop("MYSQL_USER 不可使用 root，請用網站專用帳號")
    # 資料庫名稱不能用 %s 佔位，所以只允許英文、數字與底線
    if not re.fullmatch(r"\w+", database, re.ASCII):
        stop("MYSQL_DATABASE 只能使用英文、數字與底線")

    admin = config.get("MYSQL_ADMIN_USER", "root")
    admin_password = getpass.getpass(f"請輸入 MySQL 管理員 {admin} 的密碼（不會顯示）：")
    try:
        with pymysql.connect(**db.server_options(), user=admin, password=admin_password) as conn:
            db.run(conn, f"CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            for host in ("localhost", "127.0.0.1"):
                db.run(conn, "CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (user, host, password))
                # 帳號早就存在時（例如 Node 版建過），把密碼改成 .env 的，兩邊才會一致
                db.run(conn, "ALTER USER %s@%s IDENTIFIED BY %s", (user, host, password))
                # CREATE 是結算程式建立結果資料表所需
                db.run(conn, f"GRANT SELECT, INSERT, UPDATE, DELETE, CREATE ON `{database}`.* TO %s@%s", (user, host))
            conn.select_db(database)
            schema = (config.ROOT / "app" / "schema.sql").read_text(encoding="utf-8")
            for sql in filter(None, map(str.strip, schema.split(";"))):
                db.run(conn, sql)
        # 確認 .env 的帳密真的能登入（帳號若早已存在，密碼可能不同）
        with db.connect() as conn:
            db.run(conn, "SELECT COUNT(*) FROM users")
    except pymysql.MySQLError as error:
        stop(f"資料庫設定失敗，{error.args[-1] if error.args else '原因不明'}")
    print(f"完成：資料庫 {database} 與帳號 {user} 可以使用。")


# 固定版本，避免模型作者更新後結果改變。換語言模型時，在這裡加一行，再改 .env 的 ROLE_MODEL
MODELS = {
    "Qwen3.5-4B": ("Qwen/Qwen3.5-4B", "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a"),
    "mDeBERTa-v3-base-xnli": ("MoritzLaurer/mDeBERTa-v3-base-xnli-multilingual-nli-2mil7",
                              "b5113eb38ab63efdd7f280f8c144ea8b13f978ce"),
}


def setup_models() -> None:
    from huggingface_hub import snapshot_download
    for folder in (config.role_model_dir(), config.semantic_model_dir()):
        if folder.name not in MODELS:
            stop(f"manage.py 的 MODELS 沒有 {folder.name}")
        repo, version = MODELS[folder.name]
        print(f"下載 {repo} 到 {folder}（已下載過的會跳過）")
        snapshot_download(repo, revision=version, local_dir=folder,
                          allow_patterns=["*.json", "*.safetensors", "*.jinja", "*.txt", "*.model", "LICENSE"])
    print("完成。")


def check_models() -> None:
    from app import exam, local_model, semantic
    tests = json.loads((config.ROOT / "tests" / "semantic_pairs.json").read_text(encoding="utf-8"))
    rows = [row for row in tests["check"] if row[0] in exam.SEMANTIC_ITEMS]
    scores = semantic.scores([(said, answer) for _, answer, said, _ in rows])
    wrong = [row for row, score in zip(rows, scores) if (score >= exam.SEMANTIC_MATCH) != row[3]]
    print(f"語意小模型：{len(rows)} 題答對 {len(rows) - len(wrong)} 題")
    for _, answer, said, same in wrong:
        print(f"  答錯：「{answer}」和「{said}」應該{'相符' if same else '不符'}")
    local_model.load()
    started = time.time()
    reply = local_model.chat([{"role": "user", "content": "你是肚子痛的病人，用一句繁體中文說你哪裡不舒服。"}], 0.6, 60)
    print(f"語言模型（{time.time() - started:.1f} 秒）：{reply}")


def load_models() -> None:
    """啟動網站前先載入，學員第一次說話就不用等。"""
    wanted = []
    try:
        role = ai.role_target()
    except RuntimeError as error:
        stop(str(error))
    if config.role_ai() == "auto" and role == "main":
        print("ROLE_AI=auto：" + "\n".join(detect.advice([])), flush=True)
    if isinstance(role, ai.Endpoint) and role.problems():
        stop(f"病人和家屬的 AI（ROLE_AI={config.role_ai()}）缺少：{'、'.join(role.problems())}")
    if role == "local":
        wanted.append(("演病人和家屬的模型", config.role_model_dir(), "ROLE_AI=main"))
    if config.semantic_on():
        wanted.append(("語意小模型", config.semantic_model_dir(), "SEMANTIC_CHECK=off"))
    for label, folder, turn_off in wanted:
        if not (folder / "config.json").is_file():
            if folder == config.role_model_dir():
                print("\n".join(detect.advice(detect.local_servers())))
            stop(f"找不到{label}（{folder}）。請執行 python manage.py setup-models，或在 .env 設定 {turn_off}")
    try:
        for label, folder, _ in wanted:
            print(f"載入{label}（{folder.name}）……", flush=True)
            if folder == config.role_model_dir():
                from app import local_model as model
            else:
                from app import semantic as model
            model.load()
    except ImportError:
        stop("還沒安裝 PyTorch，請執行 python -m pip install -r requirements-local.txt")
    except Exception as error:
        stop(f"模型載入失敗（{type(error).__name__}）。可能是顯示卡記憶體不足，請先關閉遊戲等程式，或在 .env 設定 ROLE_AI=main")
    print(f"病人和家屬：{ai.describe_role_target()}", flush=True)


def show_lan_urls(path: str = "/login.html") -> None:
    urls = config.lan_urls()
    print("教室裡的裝置請輸入：" + "、".join(url + path for url in urls) if urls else
          "找不到教室網路的位址，請確認這台電腦已連上網路", flush=True)


def start() -> None:
    missing = [name for name in REQUIRED if not config.get(name)]
    if missing:
        stop(f".env 尚未填寫 {'、'.join(missing)}")
    try:
        main = ai.main_endpoint()
    except RuntimeError as error:
        stop(str(error))
    if main.problems():
        stop(f"AI 服務（AI_PROVIDER={main.provider}）缺少：{'、'.join(main.problems())}，格式見 .env.example")
    host, port = config.get("HOST", "127.0.0.1"), int(config.get("PORT", "3000"))
    if config.lan_access():
        if config.is_https():
            stop("LAN_ACCESS=on 時，PUBLIC_ORIGIN 要用 http://localhost")
        host = "0.0.0.0"
    with socket.socket() as probe:
        try:
            probe.bind((host, port))
        except OSError:
            stop(f"連接埠 {port} 已被使用")
    try:
        with db.connect() as conn:
            db.run(conn, "SELECT 1 FROM auth_sessions LIMIT 1")
    except pymysql.MySQLError as error:
        stop(f"資料庫無法使用（{error.args[0] if error.args else '?'}），請確認 MySQL 已啟動，並執行過 python manage.py setup-db")

    load_models()
    print(f"網站網址：{config.public_origin()}（按 Ctrl+C 停止）", flush=True)
    if config.lan_access():
        show_lan_urls()
    if config.is_https():
        print(f"對外模式：請確認 HTTPS 通道已轉到 http://127.0.0.1:{port}", flush=True)
    uvicorn.run(
        "app.main:app", host=host, port=port, log_level="warning",
        access_log=False,  # 網址裡可能有使用者編號，不記錄
        proxy_headers=True, forwarded_allow_ips="127.0.0.1,::1",  # 只相信本機的通道程式說的 IP
        server_header=False,
        timeout_graceful_shutdown=3,
    )


def demo(lan: bool = False) -> None:
    """不需要任何金鑰或資料庫。帳號與進度只存在記憶體，對話紀錄放在暫存資料夾。"""
    import os
    import tempfile
    port = int(config.get("DEMO_PORT", "3000"))
    os.environ.update({  # 蓋過 .env，確保不會碰到正式的資料與服務
        "DEMO_MODE": "on", "LAN_ACCESS": "on" if lan else "off", "PORT": str(port), "PUBLIC_ORIGIN": f"http://localhost:{port}",
        "PRIVATE_DATA_DIR": os.path.join(tempfile.gettempdir(), "health-training-demo"),
        "AI_PROVIDER": "azure", "ROLE_AI": "main", "SEMANTIC_CHECK": "off",
    })
    host = "0.0.0.0" if lan else "127.0.0.1"
    with socket.socket() as probe:
        try:
            probe.bind((host, port))
        except OSError:
            stop(f"連接埠 {port} 已被使用，可以設定環境變數 DEMO_PORT 換一個")
    print(f"體驗模式：{config.public_origin()}（按 Ctrl+C 停止）\n"
          "登入頁可選「學員」或「教師」身分；資料只存在記憶體，關掉就消失。", flush=True)
    if lan:
        show_lan_urls()
    uvicorn.run("app.main:app", host=host, port=port, log_level="warning", access_log=False,
                server_header=False, timeout_graceful_shutdown=3)


def detect_ai() -> None:
    """列出本機模型、提出建議，再各傳一句話給 .env 設定的兩個 AI，確認真的能用。"""
    print("尋找本機語言模型……", flush=True)
    found, why_not = detect.scan()
    for item in found:
        models = "、".join(item.models[:5]) + ("……" if len(item.models) > 5 else "")
        print(f"  ✔ {item.label}：{models}")
    if why_not:
        print(f"  ✘ 本專案的 PyTorch 模型：{why_not}")
    print("\n".join(["", *detect.advice(found), ""]))

    hello = [{"role": "user", "content": "請用一句繁體中文打招呼。"}]
    try:
        targets = [("案例生成與評分", ai.main_endpoint()), ("病人和家屬", ai.role_target())]
    except RuntimeError as error:
        stop(str(error))
    for label, target in targets:
        if target == "main":
            print(f"{label}：與案例生成相同")
            continue
        if target == "local":
            print(f"{label}：本機 PyTorch 模型（用 python manage.py check-models 測試）")
            continue
        name = target.preset.label + (f"（{target.model}）" if target.model else "")
        if target.problems():
            print(f"{label}：{name} 缺少 {'、'.join(target.problems())}")
            continue
        started = time.time()
        try:
            reply = ai.send(target, hello, temperature=0.3, max_tokens=60)
            print(f"{label}：{name} 可以使用（{time.time() - started:.1f} 秒）：{reply.strip()}")
        except ai.AIError as error:
            print(f"{label}：{name} 連線失敗（{error.status or '連不上或逾時'}）")


COMMANDS = {"setup": setup, "setup-db": setup_db, "setup-models": setup_models, "check-models": check_models,
            "start": start, "demo": demo, "demo-lan": lambda: demo(lan=True), "detect-ai": detect_ai}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    COMMANDS[sys.argv[1]]()
