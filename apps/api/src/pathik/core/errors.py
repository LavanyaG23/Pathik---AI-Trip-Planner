from dataclasses import dataclass, field


@dataclass(frozen=True)
class FieldError:
    field: str
    message: str
    rule: str | None = None


class ApiError(Exception):
    """An error with a stable machine-readable code, rendered as RFC 7807 problem+json."""

    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        detail: str,
        *,
        errors: list[FieldError] | None = None,
        retry_after_seconds: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.errors = errors
        self.retry_after_seconds = retry_after_seconds
        self.headers = headers or {}


_NOT_FOUND = {
    "chat_not_found": "Chat not found",
    "expense_not_found": "Expense not found",
    "artifact_not_found": "Artifact not found",
    "run_not_found": "Run not found",
    "city_not_found": "City not found",
}


def not_found(code: str) -> ApiError:
    title = _NOT_FOUND.get(code, "Not Found")
    return ApiError(404, code, title, f"{title}.")


def unauthenticated(detail: str = "Authentication is required.") -> ApiError:
    return ApiError(
        401,
        "unauthenticated",
        "Unauthenticated",
        detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def invalid_request(detail: str, errors: list[FieldError] | None = None) -> ApiError:
    return ApiError(422, "invalid_request", "Invalid Request", detail, errors=errors)


def conflict(code: str, title: str, detail: str) -> ApiError:
    return ApiError(409, code, title, detail)


@dataclass
class ErrorCollector:
    """Accumulates field errors so a request can report all of them at once."""

    errors: list[FieldError] = field(default_factory=list)

    def add(self, field_name: str, message: str, rule: str | None = None) -> None:
        self.errors.append(FieldError(field_name, message, rule))

    def raise_if_any(self, detail: str = "The request does not match the required schema.") -> None:
        if self.errors:
            raise invalid_request(detail, self.errors)
