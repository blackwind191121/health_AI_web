"""網站入口：把各個檔案的網址接起來。讀程式可以從這裡開始。"""
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import case_routes, chat_routes, classroom, config, demo, login, security, teacher_routes
from .errors import ApiError, log_error

config.public_origin()  # 設定有誤時，啟動當下就停止
config.private_dir()
config.lan_networks()
if config.demo_mode():  # 體驗模式：換掉登入、資料庫與 AI，見 app/demo.py
    demo.install()

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def error_response(error: ApiError) -> JSONResponse:
    body = {"ok": False, "error": error.message}
    if error.code:
        body["code"] = error.code
    return JSONResponse(body, error.status)


@app.exception_handler(ApiError)
async def handle_api_error(request: Request, error: ApiError):
    return error_response(error)


@app.middleware("http")
async def every_request(request: Request, call_next):
    """每個請求都會先經過這裡。"""
    path = request.url.path
    is_api = path.startswith(("/api/", "/api3001/", "/case/"))
    try:
        security.check_client(request)
        if is_api:
            security.check_request(request)
        response = await call_next(request)
    except ApiError as error:
        response = error_response(error)
    except Exception as error:  # 沒預料到的錯誤：細節只留分類，不給瀏覽器看
        log_error("application", error)
        response = error_response(ApiError(500, "服務暫時無法使用"))

    response.headers.update(security.security_headers())
    if is_api:
        response.headers["Cache-Control"] = "no-store"
    elif "/NPC_image/" in path and response.status_code == 200:
        response.headers["Cache-Control"] = "public, max-age=604800, immutable"
    else:
        response.headers["Cache-Control"] = "public, max-age=0"
    return response


@app.get("/health")
def health():
    return {"ok": True}


app.include_router(login.router)
app.include_router(demo.router)  # 沒開體驗模式時回 404
app.include_router(case_routes.router)
app.include_router(chat_routes.router)
app.include_router(teacher_routes.router)
app.include_router(classroom.router)

# ---------- 網頁檔案：只公開列出來的頁面與資料夾 ----------

PAGES = ["index.html", "login.html", "AI_atmosphere.html", "dialogue.html", "pain-control.html", "teacher.html", "favicon.ico"]


def add_page(url: str, filename: str) -> None:
    app.add_api_route(url, lambda: FileResponse(config.PUBLIC_DIR / filename), methods=["GET", "HEAD"])


add_page("/", "index.html")
for page in PAGES:
    add_page(f"/{page}", page)
for folder in ("css", "js", "images", "NPC_image"):
    app.mount(f"/{folder}", StaticFiles(directory=config.PUBLIC_DIR / folder))
app.mount("/health_AI_web/NPC_image", StaticFiles(directory=config.PUBLIC_DIR / "NPC_image"))
