class Cancelled(Exception):
    """The job was canceled; stop at the next safe point."""


class LLMError(RuntimeError):
    """A model call failed in a way that retrying will not fix."""
