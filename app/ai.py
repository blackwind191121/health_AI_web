"""呼叫 AI。

兩個用途，各自可以接不同的服務（設定方式見 .env.example）：
  chat       案例生成、考核評分、護理師：AI_PROVIDER 決定用哪一家，預設 Azure OpenAI
  role_chat  病人和家屬：ROLE_AI 決定，可以用自己的顯示卡、本機的 Ollama 等程式，或跟 chat 一樣
"""
import random
import threading
import time

import httpx

from . import config, detect, providers
from .errors import log_error
from .providers import Endpoint

MAX_WAIT_SECONDS = 20
_client = httpx.Client()  # 整個程式共用一個，不用每次重新建立加密連線


class AIError(Exception):
    """AI 沒有給出可用的回答。status 是服務回傳的 HTTP 狀態碼；連不上或逾時則是 None。"""

    def __init__(self, status: int | None = None, retry_after: float = 0):
        super().__init__(status)
        self.status = status
        self.retry_after = retry_after


def _provider(name: str) -> str:
    if name not in providers.PRESETS:
        raise RuntimeError(f"不認得 AI 服務「{name}」，可用的有：{'、'.join(providers.PRESETS)}")
    return name


def _endpoint(provider: str, prefix: str, timeout_ms: str) -> Endpoint:
    """依 .env 組出連線設定。prefix 是 AI 或 ROLE_AI。"""
    preset = providers.PRESETS[provider]
    if preset.style == "azure":  # 沿用原本的 AZURE_* 設定名稱
        url = config.get("AZURE_OPENAI_ENDPOINT").rstrip("/")
        if url and "api-version=" not in url:
            url += ("&" if "?" in url else "?") + "api-version=" + config.get("AZURE_API_VERSION", "2024-06-01")
        key = config.get("AZURE_OPENAI_KEY")
    else:
        url = config.get(f"{prefix}_BASE_URL") or config.get(f"{provider.upper()}_BASE_URL", preset.base_url)
        key = config.get(f"{prefix}_API_KEY")
    return Endpoint(provider, url, key, config.get(f"{prefix}_MODEL"),
                    int(config.get(f"{prefix}_TIMEOUT_MS", timeout_ms)) / 1000)


def main_endpoint() -> Endpoint:
    return _endpoint(_provider(config.get("AI_PROVIDER", "azure")), "AI",
                     config.get("AZURE_OPENAI_TIMEOUT_MS", "30000"))


# ---------- 送出對話 ----------

def send(endpoint: Endpoint, messages: list[dict], temperature: float, max_tokens: int,
         timeout: float | None = None) -> str:
    url, headers, body = providers.request(endpoint, messages, temperature, max_tokens)
    try:
        response = _client.post(url, headers=headers, json=body, timeout=timeout or endpoint.timeout)
    except httpx.HTTPError:
        raise AIError() from None
    if response.status_code != 200:
        wait = response.headers.get("retry-after", "")
        raise AIError(response.status_code, float(wait) if wait.isdigit() else 0)
    try:
        return providers.answer(endpoint, response.json())
    except (ValueError, KeyError, IndexError, TypeError):
        raise AIError(response.status_code) from None


def chat(messages: list[dict], temperature: float, max_tokens: int, timeout: float | None = None) -> str:
    """送出對話，回傳 AI 的文字。messages 的格式是 [{"role": "system", "content": "..."}, ...]"""
    return send(main_endpoint(), messages, temperature, max_tokens, timeout)


# ---------- 病人和家屬 ----------

_auto_lock = threading.Lock()
_auto: Endpoint | str | None = None  # ROLE_AI=auto 偵測一次就記住，不用每句話都重找


def role_target() -> Endpoint | str:
    """病人和家屬交給誰："local"（本專案的 PyTorch 模型）、"main"（同 chat），或一個 Endpoint。"""
    choice = config.role_ai()
    if choice == "local":
        return "local"
    if choice in ("main", "azure"):  # azure 是舊的寫法，當時 chat 只能用 Azure
        return "main"
    if choice != "auto":
        return _endpoint(_provider(choice), "ROLE_AI", "60000")
    global _auto
    with _auto_lock:
        if _auto is None:
            found, _ = detect.scan()
            chosen = detect.pick(found, config.get("ROLE_AI_MODEL"))
            if chosen is None:
                _auto = "main"
            elif chosen[0].provider == "local":
                _auto = "local"
            else:
                server, model = chosen
                _auto = Endpoint(server.provider, server.url, model=model,
                                 timeout=int(config.get("ROLE_AI_TIMEOUT_MS", "60000")) / 1000)
        return _auto


def describe_role_target() -> str:
    target = role_target()
    if target == "local":
        return f"本機 PyTorch 模型（{config.role_model_dir().name}）"
    if target == "main":
        endpoint = main_endpoint()
        return f"{endpoint.preset.label}（與案例生成相同）"
    return f"{target.preset.label}（{target.model}）"


def role_chat(messages: list[dict], temperature: float, max_tokens: int) -> str:
    """病人和家屬的台詞。本機模型失敗時不會偷偷改用雲端，以免產生費用。"""
    target = role_target()
    if target == "main":
        return chat(messages, temperature=temperature, max_tokens=max_tokens)
    if isinstance(target, Endpoint):
        return send(target, messages, temperature, max_tokens)
    from . import local_model  # 用到才載入，沒有顯示卡的人不需要安裝 PyTorch
    try:
        return local_model.chat(messages, temperature, max_tokens)
    except Exception as error:  # 例如顯示卡記憶體不足
        log_error("local_model", error)
        raise AIError() from None


def chat_with_retry(messages: list[dict], retries: int = 3, **options) -> str:
    """服務忙線（429）或故障（5xx）時等一下再試；其他錯誤重試也沒用，直接失敗。"""
    for attempt in range(retries + 1):
        try:
            return chat(messages, **options)
        except AIError as error:
            temporary = error.status is not None and (error.status == 429 or error.status >= 500)
            if not temporary or attempt == retries:
                raise
            wait = error.retry_after or 0.5 * 2 ** attempt + random.random() / 10
            time.sleep(min(wait, MAX_WAIT_SECONDS))
    raise AssertionError("不會執行到這裡")
