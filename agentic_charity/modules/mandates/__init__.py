from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from ...core.db import audit
from ...core.modules import Module
from ...core.security import approver, check_csrf, current_user, get_db
from ...core.taxonomy import SECTORS
from ...web import render
from . import service
from .models import DEFAULT_WEIGHTS, Mandate

router = APIRouter()


@router.get("/staff/mandates")
def listing(request: Request, user=Depends(current_user), db=Depends(get_db)):
    ctx = request.app.state.ctx
    rows = [(m, service.spent(ctx, db, m)) for m in db.scalars(select(Mandate).order_by(Mandate.id))]
    return render(request, "mandates.html", user=user, rows=rows)


@router.get("/staff/mandates/new")
def new(request: Request, user=Depends(approver)):
    return render(request, "mandate_form.html", user=user, values={}, error="", weights=DEFAULT_WEIGHTS)


@router.post("/staff/mandates/new", dependencies=[Depends(check_csrf)])
async def create(request: Request, user=Depends(approver), db=Depends(get_db)):
    form = {k: str(v).strip() for k, v in (await request.form()).items()}

    def number(name, default=None, low=0, high=2_000_000_000):
        raw = form.get(name, "").replace(" ", "")
        value = default if not raw and default is not None else int(raw)
        if not low <= value <= high:
            raise ValueError(name)
        return value

    field = "name"
    try:
        if not 3 <= len(form.get("name", "")) <= 200:
            raise ValueError
        field = "amounts"
        budget, minimum, maximum = number("budget", low=1), number("min_amount", 0), number("max_amount", low=1)
        if minimum > maximum:
            raise ValueError
        field = "countries"
        countries = service.parse_countries(form.get("countries", ""))
        field = "sectors"
        sectors = {s: p for s in SECTORS if (p := number("sector_" + s, 0, 0, 3))}
        if not sectors:
            raise ValueError
        field = "weights"
        weights = {k: number("weight_" + k, v, 0, 100) for k, v in DEFAULT_WEIGHTS.items()}
        if not sum(weights.values()):
            raise ValueError
        max_risk = number("max_risk", 50, 0, 100)
    except ValueError:
        return render(request, "mandate_form.html", status_code=422, user=user, values=form, error=field,
                      weights=DEFAULT_WEIGHTS)
    mandate = Mandate(name=form["name"], purpose=form.get("purpose", "")[:3000], budget=budget, min_amount=minimum,
                      max_amount=maximum, allow_partial="allow_partial" in form,
                      organizations_only="organizations_only" in form, max_risk=max_risk, sectors=sectors,
                      countries=countries, weights=weights, created_by=user.username)
    db.add(mandate)
    db.flush()
    audit(db, user.username, "mandate.created", f"mandate:{mandate.id}")
    db.commit()
    return RedirectResponse(f"/staff/mandates/{mandate.id}", 303)


@router.get("/staff/mandates/{mandate_id}")
def detail(mandate_id: int, request: Request, user=Depends(current_user), db=Depends(get_db)):
    mandate = db.get(Mandate, mandate_id)
    if mandate is None:
        raise HTTPException(404, "Mandate not found")
    return render(request, "mandate.html", user=user, plan=service.plan(request.app.state.ctx, db, mandate))


@router.post("/staff/mandates/{mandate_id}/toggle", dependencies=[Depends(check_csrf)])
def toggle(mandate_id: int, user=Depends(approver), db=Depends(get_db)):
    mandate = db.get(Mandate, mandate_id)
    if mandate is None:
        raise HTTPException(404, "Mandate not found")
    mandate.active = not mandate.active
    audit(db, user.username, "mandate.toggled", f"mandate:{mandate.id}", active=mandate.active)
    db.commit()
    return RedirectResponse(f"/staff/mandates/{mandate_id}", 303)


MODULE = Module("mandates", router, requires=["intake", "assessment"],
                handlers={"application.view": service.on_view})
