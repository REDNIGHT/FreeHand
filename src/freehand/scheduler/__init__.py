"""Wake existing conversations through the local service."""
from freehand.runtime import auth

from .engine import Scheduler
from .storage import Store

__all__ = ["Scheduler", "revoke"]


def revoke(sid):
    """CLI lifecycle events need no Hub or background dispatch thread."""
    Store(auth.home()).revoke(sid)
