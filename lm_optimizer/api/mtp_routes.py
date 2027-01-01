"""Read-only MTP capability listing for the WebUI."""
from fastapi import APIRouter

from lm_optimizer.services.mtp_models import (
    build_rows,
    collect_reports,
    list_lms_models,
    load_mtp_support,
)

router = APIRouter()


@router.get("/lab/mtp-models")
def get_mtp_models() -> dict:
    models = list_lms_models(may_start=False)  # looking at a page must not start a program
    support = load_mtp_support()
    reports = collect_reports()
    return {"models": build_rows(models, support, reports)}
