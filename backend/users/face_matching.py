"""Embedding matching for face identification.

Supports both model generations stored in FaceSample.embedding:
- 512-d L2-normalized ArcFace vectors (insightface buffalo_s) -> cosine similarity
- 128-d face-api.js vectors (legacy) -> Euclidean distance

Distance/similarity is always reported so callers can log "best_distance".
"""
import logging
import os

import numpy as np

from .models import FaceSample

logger = logging.getLogger(__name__)

# buffalo_s (ArcFace): same-person cosine typically > 0.5,
# impostors < 0.3. Legacy face-api 128-d keeps the historical 0.6 Euclidean cut.
# Both are env-tunable for field calibration without code changes.
COSINE_THRESHOLD = float(os.environ.get('FACE_COSINE_THRESHOLD', '0.50'))
EUCLIDEAN_THRESHOLD = float(os.environ.get('FACE_EUCLIDEAN_THRESHOLD', '0.60'))

# Optional enforcement: only FaceProfiles approved by an admin
# (is_verified=True) may match. Off by default so self-registration keeps
# working; enable with FACE_REQUIRE_VERIFIED=1 once profiles are vetted.
REQUIRE_VERIFIED = os.environ.get('FACE_REQUIRE_VERIFIED', '').lower() in ('1', 'true', 'yes')


def _as_vector(embedding):
    try:
        vec = np.asarray(embedding, dtype=np.float64).ravel()
        if vec.size == 0 or not np.isfinite(vec).all():
            return None
        return vec
    except Exception:
        return None


def _score_pair(query, stored):
    """Return (matched, distance, similarity). Lower distance / higher sim = better."""
    if query.size == stored.size == 512:
        q = query / max(np.linalg.norm(query), 1e-9)
        s = stored / max(np.linalg.norm(stored), 1e-9)
        similarity = float(np.dot(q, s))
        return similarity >= COSINE_THRESHOLD, round(1.0 - similarity, 4), round(similarity, 4)
    if query.size == stored.size == 128:
        distance = float(np.linalg.norm(query - stored))
        return distance < EUCLIDEAN_THRESHOLD, round(distance, 4), None
    return False, None, None


def match_embedding(embedding, person_id=None):
    """1:N identification against all stored samples.

    Returns dict with matched/person/distance/similarity/metric/sample_id.
    """
    query = _as_vector(embedding)
    if query is None:
        return {'matched': False, 'reason': 'embedding غير صالح'}

    qs = FaceSample.objects.select_related('profile__person').all()
    if person_id is not None:
        qs = qs.filter(profile__person_id=person_id)
    if REQUIRE_VERIFIED:
        qs = qs.filter(profile__is_verified=True)

    best = None
    for sample in qs.iterator():
        stored = _as_vector(sample.embedding)
        if stored is None or stored.size != query.size:
            continue
        matched, distance, similarity = _score_pair(query, stored)
        key = distance if distance is not None else float('inf')
        if best is None or key < best['distance']:
            best = {
                'matched': matched,
                'person': sample.profile.person,
                'distance': distance,
                'similarity': similarity,
                'metric': 'cosine' if query.size == 512 else 'euclidean',
                'sample_id': sample.pk,
                'pose': sample.pose,
            }

    if best is None:
        return {'matched': False, 'reason': 'لا توجد عينات وجوه مسجلة'}
    if not best['matched']:
        return {'matched': False, 'reason': 'وجه غير معروف',
                'distance': best['distance'], 'similarity': best['similarity']}
    return best


def verify_person(person_id, embedding):
    """1:1 verification against one person's samples."""
    result = match_embedding(embedding, person_id=person_id)
    if result.get('reason') == 'لا توجد عينات وجوه مسجلة':
        return {'verified': False, 'reason': 'لا توجد بيانات وجه لهذا الشخص'}
    if not result.get('matched'):
        return {'verified': False, 'distance': result.get('distance'),
                'similarity': result.get('similarity')}
    return {'verified': True, 'distance': result.get('distance'),
            'similarity': result.get('similarity'), 'person': result['person']}
