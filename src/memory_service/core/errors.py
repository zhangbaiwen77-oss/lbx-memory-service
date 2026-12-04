class MemoryError(Exception):
    code = "internal_error"

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}


class IdentityError(MemoryError):
    code = "invalid_identity"
