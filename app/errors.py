"""Errors that are safe to show to the user."""


class BusinessError(Exception):
    """A request that breaks a business rule. The message is shown in the UI."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.message = message
        self.status = status
