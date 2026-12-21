class CribleError(Exception):
    """Base error for blocking Crible failures."""


class BlockingError(CribleError):
    def __init__(self, errors: str | list[str]):
        self.errors = [errors] if isinstance(errors, str) else list(errors)
        super().__init__("\n".join(self.errors))
