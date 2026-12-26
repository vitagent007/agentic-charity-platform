import io

from fastapi import APIRouter, Depends, Form, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from ...core.db import audit
from ...core.modules import Module
from ...core.security import approver, check_csrf, current_user, get_db
from ...web import render
from ..intake.models import Application
from . import service, watchlist
from .models import WatchlistEntry

router = APIRouter()


def _application(db, application_id: int) -> Application:
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(404, "Application not found")
    return application


@router.post("/staff/applications/{application_id}/assess", dependencies=[Depends(check_csrf)])
def reassess(application_id: int, request: Request, user=Depends(current_user), db=Depends(get_db)):
    service.assess(request.app.state.ctx, db, _application(db, application_id), user.username)
    db.commit()
    return RedirectResponse(f"/staff/applications/{application_id}", 303)


@router.post("/staff/applications/{application_id}/resolve", dependencies=[Depends(check_csrf)])
def resolve(application_id: int, key: str = Form(), note: str = Form(min_length=3, max_length=2000),
            user=Depends(current_user), db=Depends(get_db)):
    service.resolve(db, _application(db, application_id), key, note.strip(), user.username)
    db.commit()
    return RedirectResponse(f"/staff/applications/{application_id}", 303)


@router.get("/staff/watchlists")
def lists(request: Request, user=Depends(current_user), db=Depends(get_db)):
    rows = db.execute(select(WatchlistEntry.list_name, func.count(func.distinct(WatchlistEntry.entry_id)))
                      .group_by(WatchlistEntry.list_name)).all()
    return render(request, "watchlists.html", user=user, lists=rows)


@router.post("/staff/watchlists", dependencies=[Depends(check_csrf)])
def upload(request: Request, file: UploadFile, list_name: str = Form(min_length=2, max_length=100),
           user=Depends(approver), db=Depends(get_db)):
    try:
        count = watchlist.import_csv(db, list_name.strip(), io.TextIOWrapper(file.file, encoding="utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(400, f"Could not import the list: {exc}") from exc
    audit(db, user.username, "watchlist.imported", list_name, entries=count)
    db.flush()
    # A new list can change any open case, so screen them again.
    for application in db.scalars(select(Application).where(
            Application.outcome.is_(None), Application.withdrawn_at.is_(None))):
        service.assess(request.app.state.ctx, db, application, user.username)
    db.commit()
    return RedirectResponse("/staff/watchlists", 303)


MODULE = Module("assessment", router, requires=["intake"], handlers={
    "application.submitted": service.on_submitted,
    "application.view": service.on_view,
})
