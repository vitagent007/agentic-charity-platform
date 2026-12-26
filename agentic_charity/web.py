from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from . import PRODUCT_DESCRIPTOR, PRODUCT_NAME
from .core.security import csrf_token
from .core.taxonomy import SECTORS, country_choices, country_name
from .wording import finding_text, question_text, t

templates = Jinja2Templates(Path(__file__).parent / "templates")


def render(request: Request, name: str, status_code: int = 200, **context):
    settings = request.app.state.ctx.settings

    def money(value, currency=None):
        return f"{value:,}".replace(",", "\u00a0") + " " + (currency or settings.currency)

    context = {
        "settings": settings, "product_name": PRODUCT_NAME, "product_descriptor": PRODUCT_DESCRIPTOR,
        "enabled": request.app.state.ctx.enabled, "user": None,
        "t": t, "csrf": csrf_token(request), "money": money,
        "country": country_name, "countries": country_choices(), "sectors": SECTORS,
        "finding_text": finding_text, "question_text": question_text, **context,
    }
    return templates.TemplateResponse(request, name, context, status_code=status_code)
