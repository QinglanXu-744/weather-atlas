"""Errors that can be safely returned to the client."""


class AppError(Exception):
    def __init__(self, message, status=400, code="invalid_input"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
