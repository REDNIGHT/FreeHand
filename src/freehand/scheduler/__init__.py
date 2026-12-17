"""Session wake plans. Only the dedicated worker opens a conversation."""
from freehand.runtime import auth

from .engine import Scheduler, main
from .storage import Store

__all__ = ["Scheduler", "main", "revoke"]


def revoke(sid):
    """CLI lifecycle events need no Hub or background dispatch thread."""
    Store(auth.home()).revoke(sid)
