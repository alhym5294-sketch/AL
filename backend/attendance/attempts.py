"""Face-match attempt logging — never breaks the request it serves."""
import logging

from .models import FaceMatchAttempt

logger = logging.getLogger(__name__)


def log_face_attempt(*, endpoint, result, reason='', person=None, schedule=None,
                     distance=None, similarity=None, metric='', created_by=None):
    try:
        return FaceMatchAttempt.objects.create(
            endpoint=endpoint, result=result, reason=(reason or '')[:300],
            person=person, schedule=schedule, distance=distance,
            similarity=similarity, metric=metric or '', created_by=created_by)
    except Exception:
        logger.exception('Failed to log face match attempt')
        return None
