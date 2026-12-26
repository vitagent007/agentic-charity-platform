import time
from collections import defaultdict
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import PRODUCT_DESCRIPTOR, PRODUCT_NAME
from .config import Settings
from .core.db import Base, make_session_factory
from .core.modules import Context, load_modules
from .core.security import authenticate, check_csrf, get_db
from .web import render

LOGIN_ATTEMPTS, LOGIN_WINDOW = 5, 300


def build_context(settings: Settings) -> Context:
    modules = load_modules(settings.modules)
    sessions = make_session_factory(settings.database_url)
    Base.metadata.create_all(sessions.kw["bind"])
    key = None
    if "registry" in settings.modules:
        from .modules.registry.ledger import load_key
        key = load_key(settings.data_dir)
    context = Context(settings, sessions, modules, key)
    context.modules = modules
    return context


def create_app(settings: Settings | None = None) -> FastAPI:
    ctx = build_context(settings or Settings.from_env())
    app = FastAPI(title=PRODUCT_NAME, summary=PRODUCT_DESCRIPTOR, version="0.1.0", docs_url="/api/docs", redoc_url=None)
    app.state.ctx, app.state.sessions = ctx, ctx.sessions
    failures = defaultdict(list)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        # Applicant links are secrets in the URL, so they must not leak through Referer or caches.
        response.headers["Referrer-Policy"] = "same-origin"
        if request.url.path.startswith(("/status", "/staff", "/apply/chat")):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path != "/api/docs":
            response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
        return response

    app.add_middleware(SessionMiddleware, secret_key=ctx.settings.secret_key, https_only=ctx.settings.cookie_secure,
                       same_site="lax", max_age=12 * 3600)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 303:
            return RedirectResponse(exc.headers["Location"], 303)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": exc.detail}, exc.status_code)
        return render(request, "error.html", status_code=exc.status_code, message=str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError):
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()]}, 422)
        return render(request, "error.html", status_code=422, message="Check the form fields and try again")

    @app.get("/", include_in_schema=False)
    def home(request: Request):
        return render(request, "home.html")

    @app.get("/login", include_in_schema=False)
    def login_form(request: Request):
        return render(request, "login.html", failed=False)

    @app.post("/login", include_in_schema=False, dependencies=[Depends(check_csrf)])
    def login(request: Request, username: str = Form(), password: str = Form(max_length=500), db=Depends(get_db)):
        recent = failures[username] = [at for at in failures[username] if at > time.monotonic() - LOGIN_WINDOW]
        if len(recent) >= LOGIN_ATTEMPTS:
            raise HTTPException(429, "Too many attempts. Try again in five minutes.")
        user = authenticate(db, username, password)
        if user is None:
            recent.append(time.monotonic())
            return render(request, "login.html", status_code=401, failed=True)
        failures.pop(username, None)
        request.session.clear()
        request.session["user_id"] = user.id
        return RedirectResponse("/staff", 303)

    @app.post("/logout", include_in_schema=False, dependencies=[Depends(check_csrf)])
    def logout(request: Request):
        request.session.clear()
        return RedirectResponse("/", 303)

    for module in ctx.modules:
        app.include_router(module.router, include_in_schema=False) if module.name not in ("intake", "registry") \
            else app.include_router(module.router)
    app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"))
    return app
