"""Cooperative cancellation shared by repository processing workers."""
from ..models import RepositoryProcessingRun


CANCEL_REQUESTED_MESSAGE = "Processing stop requested by user."
CANCELLED_MESSAGE = "Processing was stopped by the user. Completed work was preserved."


class ProcessingCancelled(RuntimeError):
    """Raised at a safe worker checkpoint after a user requests stop."""


def cancellation_requested(repository_id, commit_sha):
    run = RepositoryProcessingRun.query.filter_by(
        repository_import_id=repository_id, commit_sha=commit_sha).first()
    return bool(run and run.status in {"queued", "processing"}
        and (run.error_message or "").startswith(CANCEL_REQUESTED_MESSAGE))


def raise_if_processing_cancelled(repository_id, commit_sha):
    if cancellation_requested(repository_id, commit_sha):
        raise ProcessingCancelled(CANCELLED_MESSAGE)
