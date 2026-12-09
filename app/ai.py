"""呼叫 AI。chat 用 Azure；role_chat 給病人和家屬用，可以改成自己電腦上的模型。"""
import random
import time

import httpx

from . import config
from .errors import log_error

MAX_WAIT_SECONDS = 20
_client = httpx.Client()  # 整個程式共用一個，不用每次重新建立加密連線


class AIError(Exception):
    """AI 沒有給出可用的回答。status 是 Azure 的 HTTP 狀態碼；連不上或逾時則是 None。"""

    def __init__(self, status: int | None = None, retry_after: float = 0):
        super().__init__(status)
        self.status = status
        self.retry_after = retry_after


def _endpoint() -> str:
    url = config.get("AZURE_OPENAI_ENDPOINT").rstrip("/")
    if "api-version=" not in url:
        url += ("&" if "?" in url else "?") + "api-version=" + config.get("AZURE_API_VERSION", "2024-06-01")
    return url


def chat(messages: list[dict], temperature: float, max_tokens: int, timeout: float | None = None) -> str:
    """送出對話，回傳 AI 的文字。messages 的格式是 [{"role": "system", "content": "..."}, ...]"""
    timeout = timeout or int(config.get("AZURE_OPENAI_TIMEOUT_MS", "30000")) / 1000
    try:
        response = _client.post(
            _endpoint(),
            headers={"api-key": config.get("AZURE_OPENAI_KEY")},
            json={"messages": messages, "temperature": temperature, "max_tokens": max_tokens},
            timeout=timeout,
        )
    except httpx.HTTPError:
        raise AIError() from None
    if response.status_code != 200:
        wait = response.headers.get("retry-after", "")
        raise AIError(response.status_code, float(wait) if wait.isdigit() else 0)
    try:
        return response.json()["choices"][0]["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError):
        raise AIError(response.status_code) from None


def role_chat(messages: list[dict], temperature: float, max_tokens: int) -> str:
    """病人和家屬的台詞。由 .env 的 ROLE_AI 決定用自己的顯示卡（local）或 Azure（azure）。"""
    if config.role_ai() == "azure":
        return chat(messages, temperature=temperature, max_tokens=max_tokens)
    from . import local_model  # 用到才載入，只用 Azure 的人不需要安裝 PyTorch
    try:
        return local_model.chat(messages, temperature, max_tokens)
    except Exception as error:  # 例如顯示卡記憶體不足；不會偷偷改用 Azure，以免產生費用
        log_error("local_model", error)
        raise AIError() from None


def chat_with_retry(messages: list[dict], retries: int = 3, **options) -> str:
    """Azure 忙線（429）或故障（5xx）時等一下再試；其他錯誤重試也沒用，直接失敗。"""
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
