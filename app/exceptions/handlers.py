from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


_VALIDATION_MESSAGES = {
    "missing": "Field required",
    "extra_forbidden": "Extra inputs are not permitted",
    "json_invalid": "JSON decode error",
    "string_type": "Expected a string",
    "string_too_short": "String is too short",
    "string_too_long": "String is too long",
    "uuid_parsing": "Expected a valid UUID",
    "int_parsing": "Expected an integer",
    "int_type": "Expected an integer",
    "bool_parsing": "Expected a boolean",
    "bool_type": "Expected a boolean",
    "literal_error": "Unsupported value",
    "greater_than_equal": "Value is below the minimum",
    "greater_than": "Value is below the permitted range",
    "less_than_equal": "Value exceeds the maximum",
    "less_than": "Value exceeds the permitted range",
}


async def request_validation_error_handler(
    _request: Request, error: RequestValidationError
) -> JSONResponse:
    details = []
    for item in error.errors():
        error_type = item["type"]
        location = item["loc"]
        if error_type == "extra_forbidden":
            location = (*location[:-1], "<extra>")
        details.append({
            "type": error_type,
            "loc": location,
            "msg": _VALIDATION_MESSAGES.get(error_type, "Invalid value"),
        })
    return JSONResponse(status_code=422, content={"detail": details})
