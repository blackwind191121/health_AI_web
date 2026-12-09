"""錯誤處理：給使用者看的錯誤，以及不洩漏內容的日誌。"""
import json
import sys
from datetime import datetime, timezone


class ApiError(Exception):
    """要回傳給瀏覽器的錯誤。status 是 HTTP 狀態碼，message 會直接顯示給使用者。"""

    def __init__(self, status: int, message: str, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


def log_error(category: str, error: Exception) -> None:
    """只記錄分類、錯誤種類與代碼。錯誤訊息可能含有對話或金鑰，所以不記錄。"""
    code = error.args[0] if error.args and isinstance(error.args[0], int) else None  # 例如 MySQL 的錯誤代碼
    print(json.dumps({
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "category": category,
        "error": type(error).__name__,
        "code": code,
    }), file=sys.stderr, flush=True)
