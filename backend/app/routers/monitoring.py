from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Response

from .. import monitoring
from ..auth import User, require_role

router = APIRouter(prefix="/monitoring", tags=["monitoring"])


@router.get("/search-history")
def search_history(
    response: Response,
    period: Literal["1h", "24h", "7d", "30d"] = "24h",
    end: datetime | None = None,
    user: User = Depends(require_role("hr_admin")),
):
    response.headers["Cache-Control"] = "no-store"
    return monitoring.history(period, end)


@router.post("/test-alert", status_code=202)
def test_alert(response: Response, user: User = Depends(require_role("hr_admin"))):
    response.headers["Cache-Control"] = "no-store"
    return monitoring.send_test_alert(user)
