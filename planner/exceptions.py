"""One error shape for the whole API: ``{"error": {"code": ..., "message": ..., "details": {...}}}``."""

from __future__ import annotations

from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .errors import PlannerError

_DRF_CODES = {
    400: "invalid_request",
    404: "not_found",
    405: "method_not_allowed",
    415: "unsupported_media_type",
    429: "rate_limited",
}


def _envelope(code: str, message: str, details: dict | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details or {}}}


def api_exception_handler(exc, context):
    if isinstance(exc, PlannerError):
        return Response(_envelope(exc.code, exc.message, exc.details), status=exc.status_code)

    response = drf_exception_handler(exc, context)
    if response is None:  # an unexpected error: let Django answer with a 500
        return None

    data = response.data
    if response.status_code == 400 and isinstance(data, dict) and "detail" not in data:
        message = "Invalid request: " + "; ".join(
            f"{field}: {' '.join(map(str, errors))}" for field, errors in data.items()
        )
        response.data = _envelope("invalid_request", message, {"fields": data})
    else:
        message = str(data.get("detail", "Request failed.")) if isinstance(data, dict) else str(data)
        response.data = _envelope(_DRF_CODES.get(response.status_code, "error"), message)
    return response
