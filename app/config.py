"""讀取 .env 設定。其他檔案要用設定時，一律從這裡拿。"""
import os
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
    """病人和家屬由誰演：local 是自己的顯示卡，azure 是雲端。"""
    value = get("ROLE_AI", "local")
    if value not in ("local", "azure"):
        raise RuntimeError("ROLE_AI 只能是 local 或 azure")
    return value


def semantic_on() -> bool:
    """考核初評是否使用語意小模型；關閉時只比對關鍵字。"""
    return get("SEMANTIC_CHECK", "on") == "on"


def models_dir() -> Path:
    return Path(get("MODELS_DIR", "D:/health_models"))


def role_model_dir() -> Path:
    return models_dir() / get("ROLE_MODEL", "Qwen3.5-4B")


def semantic_model_dir() -> Path:
    return models_dir() / "mDeBERTa-v3-base-xnli"
