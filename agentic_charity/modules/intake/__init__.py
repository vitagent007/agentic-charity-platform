from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select

from ...core.db import AuditEvent, audit
from ...core.modules import Module
from ...core.security import check_csrf, current_user, get_db
from ...web import render
from . import service
from .models import Application

router = APIRouter()
NUMERIC = {"beneficiaries", "urgency", "amount", "founded_year", "annual_budget"}
BUDGET = ["goods", "services", "logistics", "admin"]


@router.get("/apply")
def apply_form(request: Request):
    return render(request, "apply.html", values={}, errors={})


@router.post("/apply", dependencies=[Depends(check_csrf)])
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
    return render(request, "application.html", user=user, view=view, events=list(events))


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
