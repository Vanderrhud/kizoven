"""Errors raised by credit accounting."""


class InsufficientCreditsError(RuntimeError):
    """The account cannot cover the requested work."""

    code = "insufficient_credits"

    def __init__(self) -> None:
        super().__init__(self.code)
