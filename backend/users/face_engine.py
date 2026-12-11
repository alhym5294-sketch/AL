"""Smart face engine — InsightFace buffalo_s (SCRFD-500MF + ArcFace MBF).

Runs entirely on the server: detection, 512-d normalized embeddings, head-pose
estimation and image-quality scoring. The browser only sends JPEG frames; no
biometric template is computed or stored client-side.

Two lazy model sets share the buffalo_s pack:
- light  : detection + recognition        (~0.3s/frame on CPU) — gates & capture
- landmark: + landmark_3d_68              (~1.4s/frame)       — blink challenge only

Model pack is downloaded once by insightface into ~/.insightface/models.
"""
import io
import logging
import threading

import cv2
import numpy as np

logger = logging.getLogger(__name__)

MODEL_NAME = 'buffalo_s'
MODEL_TAG = 'insightface-buffalo_s'
EMBEDDING_DIM = 512
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
DETECTION_SIZE = (320, 320)

# Quality thresholds (0..1 score scale returned to clients)
MIN_QUALITY_SCORE = 0.45

_app = None
_app_landmarks = None
_lock = threading.Lock()


def _load(modules):
    from insightface.app import FaceAnalysis
    app = FaceAnalysis(name=MODEL_NAME, allowed_modules=modules)
    app.prepare(ctx_id=-1, det_size=DETECTION_SIZE)
    return app


def get_app():
    """Light model: detection + recognition only — fast path for gates."""
    global _app
    if _app is None:
        with _lock:
            if _app is None:
                _app = _load(['detection', 'recognition'])
                logger.info('InsightFace %s (light) ready', MODEL_NAME)
    return _app


def get_app_landmarks():
    """Heavy model adds 3D-68 landmarks — only for the blink/liveness challenge."""
    global _app_landmarks
    if _app_landmarks is None:
        with _lock:
            if _app_landmarks is None:
                _app_landmarks = _load(['detection', 'recognition', 'landmark_3d_68'])
                logger.info('InsightFace %s (landmarks) ready', MODEL_NAME)
    return _app_landmarks


def _decode_image(image_bytes):
    """JPEG/PNG bytes -> BGR ndarray, or None."""
    if not image_bytes or len(image_bytes) > MAX_UPLOAD_BYTES:
        return None
    try:
        array = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(array, cv2.IMREAD_COLOR)
        return img if img is not None and img.size else None
    except Exception:
        return None


def _pick_primary_face(faces):
    """Largest face by bbox area — the subject, not bystanders."""
    return max(faces, key=lambda f: float(f.bbox[2] - f.bbox[0]) * float(f.bbox[3] - f.bbox[1]))


def _head_pose(face):
    """Estimate yaw/pitch from the 5 SCRFD keypoints.

    kps order: [left, right, nose, left_mouth, right_mouth] in image space.
    Returns (yaw_deg, pitch_deg) — yaw>0 means the face turned toward image-left
    (the person's right), pitch>0 means looking down.
    """
    try:
        kps = face.kps
        left_eye, right_eye, nose = kps[0], kps[1], kps[2]
        mouth_l, mouth_r = kps[3], kps[4]

        eye_dist = abs(float(right_eye[0] - left_eye[0]))
        if eye_dist < 1e-3:
            return 0.0, 0.0

        eye_mid_x = (float(left_eye[0]) + float(right_eye[0])) / 2
        eye_mid_y = (float(left_eye[1]) + float(right_eye[1])) / 2
        mouth_mid_y = (float(mouth_l[1]) + float(mouth_r[1])) / 2

        # Horizontal nose offset normalized by eye distance -> yaw proxy.
        # Turn toward image-left (person's right): nose.x < eye_mid_x.
        yaw_proxy = (eye_mid_x - float(nose[0])) / eye_dist
        yaw_deg = float(np.degrees(np.arctan(yaw_proxy * 1.6)))

        # Vertical: nose position between eyes and mouth. ~0.5 is frontal;
        # smaller = looking up, larger = looking down.
        denom = max(mouth_mid_y - eye_mid_y, 1e-3)
        pitch_ratio = (float(nose[1]) - eye_mid_y) / denom
        pitch_deg = float((pitch_ratio - 0.52) * 90.0)

        return yaw_deg, pitch_deg
    except Exception:
        return 0.0, 0.0


def _pose_label(yaw_deg, pitch_deg):
    if abs(yaw_deg) <= 12 and abs(pitch_deg) <= 14:
        return 'front'
    if yaw_deg > 12:
        return 'right_15' if yaw_deg <= 28 else 'right_30'
    if yaw_deg < -12:
        return 'left_15' if yaw_deg >= -28 else 'left_30'
    if pitch_deg > 14:
        return 'down'
    if pitch_deg < -14:
        return 'up'
    return 'unknown'


def _quality(face, img):
    """Score 0..1 from detector confidence, face size, brightness and sharpness."""
    x1, y1, x2, y2 = [float(v) for v in face.bbox]
    face_w = max(x2 - x1, 1.0)
    img_h, img_w = img.shape[:2]

    score = 0.55 + 0.45 * min(float(face.det_score), 1.0)

    # Size: ~110px+ is good on a 640px-wide frame; tiny faces hurt embedding quality.
    rel_w = face_w / max(img_w, 1)
    if rel_w < 0.10:
        score -= 0.35
    elif rel_w < 0.16:
        score -= 0.15
    if rel_w > 0.75:
        score -= 0.15  # too close / cropped

    # Centering: faces near the frame edge are usually partially visible.
    cx = (x1 + x2) / 2 / max(img_w, 1)
    if cx < 0.12 or cx > 0.88:
        score -= 0.1

    # Brightness + blur on the face crop.
    xi, yi = max(int(x1), 0), max(int(y1), 0)
    xe, ye = min(int(x2), img_w), min(int(y2), img_h)
    crop = img[yi:ye, xi:xe]
    brightness = blur_var = None
    if crop.size:
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        brightness = float(gray.mean())
        blur_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        if brightness < 55 or brightness > 205:
            score -= 0.15
        if blur_var is not None and blur_var < 60:
            score -= 0.2
        elif blur_var is not None and blur_var < 150:
            score -= 0.08

    score = max(0.0, min(1.0, score))
    valid = score >= MIN_QUALITY_SCORE
    reason = '' if valid else 'جودة الصورة منخفضة — إضاءة أو وضوح غير كافٍ'
    return {
        'score': round(score, 3),
        'valid': valid,
        'reason': reason,
        'face_width': int(face_w),
        'relative_width': round(rel_w, 3),
        'brightness': round(brightness, 1) if brightness is not None else None,
        'blur': round(blur_var, 1) if blur_var is not None else None,
    }


def _eye_points(face):
    """EAR-ready eye contours (68-pt indices 36-41 / 42-47) for blink checks."""
    try:
        lm = face.landmark_3d_68[:, :2]
        return {
            'left': [[round(float(x), 1), round(float(y), 1)] for x, y in lm[36:42]],
            'right': [[round(float(x), 1), round(float(y), 1)] for x, y in lm[42:48]],
        }
    except Exception:
        return None


def analyze_frame(image_bytes, need_eyes=False):
    """Detect the primary face and return embedding + pose + quality metrics.

    need_eyes=True loads the landmark model (slower) to return eye contours
    for the client-side blink challenge. Never raises for bad input.
    """
    img = _decode_image(image_bytes)
    if img is None:
        return {'success': False, 'face_detected': False, 'reason': 'صورة غير صالحة'}

    try:
        app = get_app_landmarks() if need_eyes else get_app()
        with _lock:
            faces = app.get(img)
    except Exception as exc:  # model load / inference failure
        logger.exception('face inference failed')
        return {'success': False, 'face_detected': False, 'reason': f'خطأ في محرك التعرف: {exc}'}

    if not faces:
        return {'success': True, 'face_detected': False,
                'reason': 'لم يتم اكتشاف وجه — انظر إلى الكاميرا مباشرة'}

    face = _pick_primary_face(faces)
    yaw_deg, pitch_deg = _head_pose(face)
    embedding = np.asarray(face.normed_embedding, dtype=np.float64)
    norm = float(np.linalg.norm(embedding))
    if norm > 0:
        embedding = embedding / norm

    return {
        'success': True,
        'face_detected': True,
        'model': MODEL_TAG,
        'embedding_dim': int(embedding.shape[0]),
        'embedding': [round(float(v), 6) for v in embedding],
        'pose': _pose_label(yaw_deg, pitch_deg),
        'pose_angles': {'yaw': round(yaw_deg, 1), 'pitch': round(pitch_deg, 1)},
        'det_score': round(float(face.det_score), 4),
        'bbox': {
            'x': round(float(face.bbox[0]), 1),
            'y': round(float(face.bbox[1]), 1),
            'w': round(float(face.bbox[2] - face.bbox[0]), 1),
            'h': round(float(face.bbox[3] - face.bbox[1]), 1),
        },
        'eyes': _eye_points(face),
        'quality': _quality(face, img),
    }
