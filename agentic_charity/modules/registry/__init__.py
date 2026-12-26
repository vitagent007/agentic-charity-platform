from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select

from ...core.modules import Module
from ...core.security import approver, check_csrf, get_db
from ...web import render
from ..intake.models import Application
from . import ledger, service
from .models import ExternalRecord, Peer

router = APIRouter()


@router.get("/registry")
def listing(request: Request, db=Depends(get_db)):
    return render(request, "registry.html", projects=service.projects(db)[::-1],
                  peers=list(db.scalars(select(Peer))),
                  external=db.scalar(select(func.count()).select_from(ExternalRecord)))


@router.get("/registry/feed.json", tags=["registry"])
def feed(request: Request, db=Depends(get_db)):
    """The full signed ledger. Peers import it, and anyone can verify it."""
    ctx = request.app.state.ctx
    return ledger.feed(db, ctx.ledger_key, ctx.settings.org_name)


@router.get("/registry/verify", tags=["registry"])
def verify(request: Request, db=Depends(get_db)):
    data = feed(request, db)
    try:
        ledger.verify(data["entries"], data["public_key"])
    except ledger.LedgerError as exc:
        return {"valid": False, "entries": len(data["entries"]), "error": str(exc)}
    return {"valid": True, "entries": len(data["entries"])}


@router.get("/registry/{project_id}")
def project(project_id: str, request: Request, db=Depends(get_db)):
    found = next((p for p in service.projects(db) if p["id"] == project_id), None)
    if found is None:
        raise HTTPException(404, "Project not found")
    return render(request, "project.html", project=found)


@router.post("/staff/applications/{application_id}/publish", dependencies=[Depends(check_csrf)])
def publish(application_id: int, request: Request, user=Depends(approver), db=Depends(get_db)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(404, "Application not found")
    service.publish(request.app.state.ctx, db, application, user.username)
    db.commit()
    return RedirectResponse(f"/staff/applications/{application_id}", 303)


MODULE = Module("registry", router, requires=["intake"], handlers={
    "funding.committed": service.on_committed,
    "application.withdrawn": service.on_withdrawn,
    "application.view": service.on_view,
})
