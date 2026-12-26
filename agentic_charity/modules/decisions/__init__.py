import csv
import io

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from ...core.modules import Module
from ...core.security import approver, check_csrf, current_user, get_db
from ...web import render
from ..intake.models import Application
from . import service

router = APIRouter()


@router.post("/staff/applications/{application_id}/decide", dependencies=[Depends(check_csrf)])
def decide(application_id: int, request: Request, process: str = Form(), outcome: str = Form(),
           amount: str = Form(""), mandate_id: str = Form(""), reason: str = Form("", max_length=3000),
           publish: bool = Form(False), user=Depends(approver), db=Depends(get_db)):
    application = db.get(Application, application_id)
    if application is None:
        raise HTTPException(404, "Application not found")
    try:
        cleaned = amount.replace(" ", "").replace("\u00a0", "")
        if cleaned and not cleaned.isdecimal():
            raise service.DecisionError("The amount must be a whole number")
        service.decide(request.app.state.ctx, db, application, process, outcome, int(cleaned or 0),
                       int(mandate_id) if mandate_id.isdecimal() else None, reason.strip(), user.username, publish)
    except service.DecisionError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return RedirectResponse(f"/staff/applications/{application_id}#decision", 303)


@router.get("/staff/pilot")
def pilot(request: Request, user=Depends(current_user), db=Depends(get_db)):
    return render(request, "pilot.html", user=user, report=service.pilot_report(db))


def _cell(value) -> str:
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text  # no formulas in Excel


@router.get("/staff/pilot.csv")
def pilot_csv(user=Depends(current_user), db=Depends(get_db)):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["reference", "title", "requested", "advice", "advice_mandate", "advice_amount", "blockers",
                     "existing_outcome", "existing_amount", "agree"])
    for r in service.pilot_report(db)["rows"]:
        writer.writerow(map(_cell, [
            r["app"].reference, r["app"].title, r["app"].amount, r["advice"]["action"], r["advice"]["mandate"],
            r["advice"]["amount"], " ".join(r["advice"]["blockers"]), r["existing"].outcome,
            r["existing"].amount, r["agree"]]))
    return Response("\ufeff" + out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=pilot.csv"})


MODULE = Module("decisions", router, requires=["intake", "assessment", "mandates"], handlers={
    "mandate.spent": service.on_spent,
    "applications.decided": service.on_decided,
    "application.view": service.on_view,
})
