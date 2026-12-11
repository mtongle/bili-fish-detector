class LauncherError(RuntimeError):
    def __init__(self, message: str, *, stage: str, hint: str = ""):
        super().__init__(message)
        self.stage = stage
        self.hint = hint
