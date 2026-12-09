class KbError(Exception):
    """User-facing knowledge-base error with an HTTP status and stable code."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class ParseError(KbError):
    """Extraction failed; recorded on the document (never crashes the worker)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message, 422)
