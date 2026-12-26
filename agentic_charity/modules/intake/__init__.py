from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from ...core.db import AuditEvent, audit
from ...core.modules import Module
from ...core.security import check_csrf, current_user, get_db
from ...web import render
from . import chat, service
from .models import Application, Draft

router = APIRouter()
NUMERIC = {"beneficiaries", "urgency", "amount", "founded_year", "annual_budget"}
BUDGET = ["goods", "services", "logistics", "admin"]


@router.get("/apply/form")
def apply_form(request: Request):
    return render(request, "apply.html", values={}, errors={})


@router.post("/apply/form", dependencies=[Depends(check_csrf)])
async def apply_submit(request: Request, db=Depends(get_db)):
    form = {k: str(v) for k, v in (await request.form()).items()}
    if form.get("fax"):  # honeypot, hidden from people
        raise HTTPException(400, "Rejected")
    values = {k: v for k, v in form.items() if k not in {"csrf", "fax"} and not k.startswith("budget_")}
    values = {k: v for k, v in values.items() if v.strip() or k not in NUMERIC}
    for name in NUMERIC & values.keys():
        values[name] = values[name].replace(" ", "").replace("\u00a0", "")
    values["budget"] = {k: form.get("budget_" + k, "").replace(" ", "") or 0 for k in BUDGET}
    values["name_public"] = "name_public" in form
    values["publish_consent"] = "publish_consent" in form
    try:
        data = service.ApplicationIn(**values)
    except ValidationError as exc:
        errors = {".".join(map(str, e["loc"])) or "end_date": e["type"] for e in exc.errors()}
        return render(request, "apply.html", status_code=422, values=form, errors=errors)
    _, token = service.submit(request.app.state.ctx, db, data)
    db.commit()
    return RedirectResponse(f"/status/{token}?new=1", 303)


def _chat_page(request: Request, draft: Draft | None = None, token: str = "", status_code: int = 200, text: str = "",
               alert: str = ""):
    settings = request.app.state.ctx.settings
    values = draft.answers if draft else {}
    guided = settings.agent == "guided"
    asking = (draft.asking if draft else chat.FIELDS[0].name) if guided else ""
    recorded = [(f, chat.shown(f, values[f.name])) for f in chat.FIELDS if f.name in values]
    required = [f for f in chat.FIELDS if not f.optional]
    return render(
        request, "chat.html", status_code=status_code, token=token, text=text, alert=alert, asking=chat.BY_NAME.get(asking),
        messages=draft.messages if draft else [{"role": "assistant", "text": chat.opening(settings)}],
        recorded=recorded, ready=chat.is_ready(values), done=sum(f.name in values for f in required), total=len(required),
        closed=bool(draft) and len(draft.messages) >= chat.MAX_MESSAGES, max_text=chat.MAX_TEXT,
        budget_total=chat.budget_total(values), amount=values.get("amount"), organization=values.get("applicant_type") == "organization")


def _draft(db, token: str) -> Draft:
    draft = chat.by_token(db, token)
    if draft is None:
        raise HTTPException(404, "This application was not found. Unsent applications are deleted after 30 days.")
    return draft


@router.get("/apply")
def chat_start(request: Request):
    return _chat_page(request)


@router.post("/apply", dependencies=[Depends(check_csrf)])
def chat_first(request: Request, text: str = Form("", max_length=chat.MAX_TEXT), fax: str = Form(""), db=Depends(get_db)):
    if fax:  # honeypot, hidden from people
        raise HTTPException(400, "Rejected")
    if not text.strip():
        return RedirectResponse("/apply", 303)
    draft, token = chat.start(db, request.app.state.ctx.settings)
    chat.reply(request.app.state.ctx, db, draft, text)
    db.commit()
    return RedirectResponse(f"/apply/chat/{token}", 303)


@router.get("/apply/chat/{token}")
def chat_page(token: str, request: Request, db=Depends(get_db)):
    draft = _draft(db, token)
    if draft.application_id:
        return RedirectResponse(f"/status/{token}", 303)
    return _chat_page(request, draft, token)


@router.post("/apply/chat/{token}", dependencies=[Depends(check_csrf)])
def chat_message(token: str, request: Request, text: str = Form("", max_length=chat.MAX_TEXT), skip: str = Form(""),
                 change: str = Form(""), db=Depends(get_db)):
    draft, ctx = _draft(db, token), request.app.state.ctx
    page = RedirectResponse(f"/apply/chat/{token}", 303)
    if draft.application_id or len(draft.messages) >= chat.MAX_MESSAGES:
        return page
    try:
        if change in chat.BY_NAME:
            chat.change(draft, change, ctx.settings)
        elif skip or text.strip():
            chat.reply(ctx, db, draft, text, skip=bool(skip))
        db.commit()
    except StaleDataError:
        db.rollback()
        return _chat_page(request, _draft(db, token), token, 409, text, "Another message arrived first. Please send yours again.")
    return page


@router.post("/apply/chat/{token}/send", dependencies=[Depends(check_csrf)])
def chat_send(token: str, request: Request, publish_consent: str = Form(""), name_public: str = Form(""), db=Depends(get_db)):
    draft = _draft(db, token)
    if draft.application_id:
        return RedirectResponse(f"/status/{token}", 303)
    try:
        data = service.ApplicationIn(**chat.as_application(
            draft.answers, publish_consent=bool(publish_consent), name_public=bool(name_public)))
    except ValidationError:
        return _chat_page(request, draft, token, 422, alert="Something is still missing, or you have not given your consent.")
    try:
        application, _ = service.submit(request.app.state.ctx, db, data, token)
        draft.application_id = application.id
        db.commit()
    except (StaleDataError, IntegrityError):  # sent twice at once, the first one counts
        db.rollback()
    return RedirectResponse(f"/apply/chat/{token}" if draft.application_id is None else f"/status/{token}?new=1", 303)


@router.post("/apply/chat/{token}/delete", dependencies=[Depends(check_csrf)])
def chat_delete(token: str, db=Depends(get_db)):
    draft = _draft(db, token)
    if not draft.application_id:
        db.delete(draft)
        db.commit()
    return RedirectResponse("/apply", 303)


@router.post("/api/v1/applications", status_code=201, tags=["intake"])
def api_submit(data: service.ApplicationIn, request: Request, db=Depends(get_db)):
    """Submit an application from another system. The status URL is private to the applicant."""
    application, token = service.submit(request.app.state.ctx, db, data)
    db.commit()
    base = request.app.state.ctx.settings.base_url.rstrip("/")
    return {"reference": application.reference, "project_id": application.project_id,
            "status_url": f"{base}/status/{token}"}


def _own(db, token: str) -> Application:
    application = service.by_token(db, token)
    if application is None:
        raise HTTPException(404, "Application not found")
    return application


@router.get("/status/{token}")
def status(token: str, request: Request, new: int = 0, db=Depends(get_db)):
    return render(request, "status.html", app_=_own(db, token), token=token, new=new)


@router.post("/status/{token}/answer", dependencies=[Depends(check_csrf)])
def answer(token: str, request: Request, clarification_id: int = Form(), text: str = Form(max_length=5000),
           db=Depends(get_db)):
    application = _own(db, token)
    if text.strip():
        service.answer(request.app.state.ctx, db, application, clarification_id, text.strip())
        db.commit()
    return RedirectResponse(f"/status/{token}", 303)


@router.post("/status/{token}/withdraw", dependencies=[Depends(check_csrf)])
def withdraw(token: str, request: Request, db=Depends(get_db)):
    service.withdraw(request.app.state.ctx, db, _own(db, token))
    db.commit()
    return RedirectResponse(f"/status/{token}", 303)


@router.get("/staff")
def queue(request: Request, user=Depends(current_user), db=Depends(get_db)):
    rows, plans = [], {}
    for application in db.scalars(select(Application).order_by(Application.id.desc())):
        row = {"app": application, "plans": plans}
        request.app.state.ctx.emit("application.view", db, application=application, view=row)
        rows.append(row)
    return render(request, "queue.html", user=user, rows=rows)


@router.get("/staff/applications/{application_id}")
def detail(application_id: int, request: Request, user=Depends(current_user), db=Depends(get_db)):
    application = _by_id(db, application_id)
    view = {"app": application}
    request.app.state.ctx.emit("application.view", db, application=application, view=view)
    events = db.scalars(select(AuditEvent).where(AuditEvent.subject == application.reference).order_by(AuditEvent.id))
    draft = db.scalar(select(Draft).where(Draft.application_id == application.id))
    return render(request, "application.html", user=user, view=view, events=list(events),
                  conversation=draft.messages if draft else [])


@router.post("/staff/applications/{application_id}/ask", dependencies=[Depends(check_csrf)])
def ask(application_id: int, question: str = Form(min_length=5, max_length=2000),
        user=Depends(current_user), db=Depends(get_db)):
    application = _by_id(db, application_id)
    service.ask(db, application, user.username, question=question.strip())
    audit(db, user.username, "clarification.asked", application.reference)
    db.commit()
    return RedirectResponse(f"/staff/applications/{application_id}", 303)


def _by_id(db, application_id: int) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(404, "Application not found")
    return application


MODULE = Module("intake", router)
