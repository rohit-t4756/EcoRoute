from fastapi.responses import JSONResponse

STATUS_CODES = {
    "invalid_request":          422,
    "unknown_profile":          422,
    "origin_off_road":          422,
    "destination_off_road":     422,
    "no_route":                 404,
    "no_active_dataset":        503        
}

def problem(status_code: int, code: str, detail: str) -> JSONResponse:
    """Creates an error response in the Problem Details format (RFC 9457).

    Args:
        status_code: The HTTP status code.
        code: The error code that the frontend uses to pick its message, like no_route.
        detail: What went wrong, in one sentence.

    Returns:
        The error response that the endpoint should return.
    """
    return JSONResponse(
        content={
            "title":    "Route request failed.",
            "status":   status_code,
            "code":     code,
            "detail":   detail,
        },
        status_code=status_code,
        media_type="application/problem+json"
    )