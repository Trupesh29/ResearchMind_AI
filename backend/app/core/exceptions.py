"""Lightweight shared core exception definitions without heavy ML dependencies."""


class WorkerFencingViolation(Exception):
    """Raised when an index publication or worker operation is attempted with an expired or superseded claim token."""

    pass


class PublicationOwnershipLostError(WorkerFencingViolation):
    """Raised when publication slot ownership is lost before promotion or commit."""

    pass


class PublicationConflictError(Exception):
    """Raised when concurrent publication conflict occurs or final directory already exists."""

    pass


class CrashBoundaryException(Exception):
    """Raised when an injected test crash boundary is triggered."""

    pass
