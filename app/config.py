"""讀取 .env 設定。其他檔案要用設定時，一律從這裡拿。"""
import ipaddress
import os
import socket
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT / "public"
load_dotenv(ROOT / ".env")


def get(name: str, default: str = "") -> str:
    """沒有填寫（空字串）時也使用預設值。"""
    return os.environ.get(name) or default


def public_origin() -> str:
    """使用者在瀏覽器輸入的網址。只有本機可以用 http，其他一律要 https。"""
    url = urlsplit(get("PUBLIC_ORIGIN", "http://localhost:3000"))
    origin = f"{url.scheme}://{url.netloc}"
    if url.scheme == "https" and url.hostname:
        return origin
    if url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1"):
        return origin
    raise RuntimeError("PUBLIC_ORIGIN 必須是 https，或本機的 http://localhost")


def is_https() -> bool:
    return public_origin().startswith("https:")


# ---------- 教室網路 ----------

def lan_access() -> bool:
    """on 時，同一個網路的裝置可以用 http://這台電腦的位址:PORT 連進來。"""
    return get("LAN_ACCESS", "off") == "on"


def lan_networks() -> list:
    """允許連線的網段：家用與教室常見的私人網段，加上 .env 的 LAN_EXTRA。"""
    extra = [item.strip() for item in get("LAN_EXTRA").split(",") if item.strip()]
    return [ipaddress.ip_network(item) for item in ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", *extra)]


def in_lan(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:  # 不是 IP，例如網域名稱
        return False
    return any(ip in network for network in lan_networks())


def lan_urls() -> list[str]:
    """學生可以輸入的網址。電腦有多張網路卡時會有多個。"""
    found = {info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    return [f"http://{ip}:{get('PORT', '3000')}" for ip in sorted(found) if in_lan(ip) and not ip.startswith("127.")]


def private_dir() -> Path:
    """案例與對話紀錄的資料夾。必須在專案外面，才不可能被當成網頁公開。"""
    folder = Path(get("PRIVATE_DATA_DIR", str(Path.home() / ".health-training-data"))).resolve()
    if folder == ROOT or ROOT in folder.parents:
        raise RuntimeError("PRIVATE_DATA_DIR 必須在專案資料夾之外")
    return folder


def demo_mode() -> bool:
    """體驗模式：免登入、預寫的 AI、資料放記憶體。由 python manage.py demo 開啟，正式網站不要設定。"""
    return get("DEMO_MODE") == "on"


# ---------- 在自己的電腦跑的模型 ----------

def role_ai() -> str:
    """病人和家屬由誰演：local（自己的顯示卡）、main（同案例生成的 AI）、auto（自動偵測），
    或 providers.PRESETS 的名稱（例如 ollama）。是否為有效名稱由 ai.py 檢查。"""
    return get("ROLE_AI", "local")


def semantic_on() -> bool:
    """考核初評是否使用語意小模型；關閉時只比對關鍵字。"""
    return get("SEMANTIC_CHECK", "on") == "on"


def models_dir() -> Path:
    return Path(get("MODELS_DIR", "D:/health_models"))


def role_model_dir() -> Path:
    return models_dir() / get("ROLE_MODEL", "Qwen3.5-4B")


def semantic_model_dir() -> Path:
    return models_dir() / "mDeBERTa-v3-base-xnli"
