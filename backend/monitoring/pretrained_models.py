"""
Pre-trained models for monitoring system
Uses Ultralytics YOLO for object detection
"""
import os
import threading
from ultralytics import YOLO
import cv2
import numpy as np
from django.conf import settings

# Model cache
_loaded_models = {}


def _class_name(model, cls_id):
    """Resolve a COCO class id to its real name via the loaded model."""
    names = getattr(model, 'names', None) or {}
    return names.get(cls_id, f'class_{cls_id}')


MODEL_TYPES = {
    'exam': ('get_exam_monitoring_model', 'yolov5n.pt'),
    'smoking': ('get_smoking_detection_model', 'yolov8n.pt'),
    'danger': ('get_danger_detection_model', 'yolo11n.pt'),
    'critical': ('get_critical_danger_model', 'yolov8n.pt'),
}


# ---------------------------------------------------------------------------
# Custom trained models
#
# Models trained through the admin UI (TrainedModel records) were previously
# never used at inference time — predict_* always loaded the base COCO weights.
# _find_custom_weights resolves an active trained model per monitoring type by
# name keywords and returns its best.pt path (cached for 60s).
# ---------------------------------------------------------------------------

_CUSTOM_CACHE = {}
_custom_cache_time = 0.0
_CUSTOM_CACHE_TTL = 60.0

_TYPE_KEYWORDS = {
    'exam': ('exam', 'cheat'),
    'smoking': ('smok',),
    'danger': ('danger', 'hazard'),
    'critical': ('critical', 'violence', 'riot', 'fight'),
}

# Class names that mean "nothing bad here" in a custom classifier's output.
_NEGATIVE_TOKENS = ('normal', 'nonsmok', 'non', 'not', 'no_', 'none',
                    'background', 'safe', 'negative', 'good', 'benign')


def _find_best_pt(model_path):
    """Locate the best weights file under a trained-model directory."""
    if not model_path or not os.path.isdir(model_path):
        return None
    candidates = []
    for root, _dirs, files in os.walk(model_path):
        for f in files:
            if f.endswith('.pt'):
                candidates.append(os.path.join(root, f))
    if not candidates:
        return None
    for preferred in ('best.pt', 'model.pt'):
        for c in candidates:
            if os.path.basename(c).lower() == preferred:
                return c
    return candidates[0]


def _find_custom_weights(model_type):
    """Return the .pt path of an admin-trained model for this type, if any."""
    global _custom_cache_time
    import time
    now = time.time()
    if now - _custom_cache_time > _CUSTOM_CACHE_TTL:
        _custom_cache_time = now
        _CUSTOM_CACHE.clear()
        try:
            from monitoring.models import TrainedModel
            keywords = _TYPE_KEYWORDS.get(model_type, ())
            if keywords:
                for m in TrainedModel.objects.filter(is_active=True).order_by('-created_at'):
                    name = (m.name or '').lower()
                    if not any(k in name for k in keywords):
                        continue
                    # 'critical' models must not satisfy the 'danger' slot
                    if model_type == 'danger' and 'critical' in name:
                        continue
                    weights = None
                    if (m.training_log_path and m.training_log_path.endswith('.pt')
                            and os.path.exists(m.training_log_path)):
                        weights = m.training_log_path
                    if not weights:
                        weights = _find_best_pt(m.model_path)
                    if weights:
                        _CUSTOM_CACHE[model_type] = weights
                        break
        except Exception:
            pass
    return _CUSTOM_CACHE.get(model_type)


def _load_custom_model(model_type):
    weights = _find_custom_weights(model_type)
    if not weights:
        return None
    if weights in _loaded_models:
        return _loaded_models[weights]
    try:
        model = YOLO(weights)
        _loaded_models[weights] = model
        return model
    except Exception:
        return None


def _predict_items(model, image_path_or_array):
    """Run a custom model and return [{class, confidence}] detections.

    Handles both YOLO classifiers (probs) and detectors (boxes).
    """
    results = model(image_path_or_array, verbose=False)
    items = []
    for result in results:
        probs = getattr(result, 'probs', None)
        if probs is not None:
            names = getattr(model, 'names', {}) or {}
            top5 = probs.top5
            confs = probs.top5conf
            confs = confs.tolist() if hasattr(confs, 'tolist') else list(confs)
            for idx_t, conf in zip(top5, confs):
                if conf < 0.2:
                    continue
                idx = int(idx_t)  # top5 yields 0-dim tensors — int() for names lookup
                name = names.get(idx, names.get(str(idx), f'class_{idx}'))
                items.append({'class': str(name), 'confidence': float(conf), 'bbox': []})
            continue
        boxes = getattr(result, 'boxes', None)
        if boxes is not None:
            for box in boxes:
                cls_id = int(box.cls[0])
                items.append({
                    'class': _class_name(model, cls_id),
                    'confidence': float(box.conf[0]),
                    'bbox': box.xyxy[0].tolist(),
                })
    return items


def _is_positive_class(name):
    n = (name or '').lower()
    return not any(tok in n for tok in _NEGATIVE_TOKENS)


def _custom_detections(model_type, image_path_or_array):
    """Detections from an admin-trained model, or None if none is trained.

    Returns a (possibly empty) list of positive-class detections; callers
    return it directly so a trained 'nothing detected' is honored instead of
    falling back to the generic COCO placeholder.
    """
    model = _load_custom_model(model_type)
    if model is None:
        return None
    try:
        items = _predict_items(model, image_path_or_array)
    except Exception:
        return []
    return [it for it in items if _is_positive_class(it['class'])]


_warming = False


def warm_models_async():
    """Load every monitoring model in a background thread.

    Model loading takes ~90s cold (torch + weights); doing it inside the
    health request would block the dashboard for that whole time.
    """
    global _warming
    if _warming:
        return
    _warming = True

    def _warm():
        global _warming
        try:
            for getter_name, _filename in MODEL_TYPES.values():
                try:
                    globals()[getter_name]()
                except Exception:
                    pass
        finally:
            _warming = False

    threading.Thread(target=_warm, daemon=True).start()


def model_health():
    """Instant readiness report from the model cache.

    Missing models are warmed in the background; callers should poll until
    every entry reports ready (or an error).
    """
    health = {}
    missing = False
    for model_type, (_getter_name, filename) in MODEL_TYPES.items():
        # Types with bundled fine-tuned weights load those instead of the
        # COCO file — health must check the key the loader actually uses
        bundled = {
            'smoking': SMOKING_MODEL_PATH,
            'exam': EXAM_MODEL_PATH,
            'danger': DANGER_MODEL_PATH,
            'critical': VIOLENCE_MODEL_PATH,
        }.get(model_type)
        cache_key = bundled if bundled and os.path.exists(bundled) else filename
        ready = cache_key in _loaded_models
        if not ready:
            missing = True
        health[model_type] = {
            'ready': ready,
            'model': os.path.basename(cache_key),
            'loading': not ready,
            'custom_model': _find_custom_weights(model_type) is not None,
        }
    if missing:
        warm_models_async()
    health['warming'] = _warming
    return health

# COCO class names
COCO_CLASSES = {
    0: 'person',
    67: 'cell phone',
    73: 'book',
    63: 'laptop'
}

# Construction hazard class names (from Construction-Hazard-Detection model)
HAZARD_CLASSES = {
    0: 'person_without_helmet',
    1: 'person_without_vest',
    2: 'worker_near_machinery',
    3: 'worker_in_restricted_area',
    4: 'machinery_near_pole',
    5: 'forklift',
    6: 'safety_cone'
}

# Critical danger/violence class names
CRITICAL_DANGER_CLASSES = {
    0: 'fight',
    1: 'violence',
    2: 'fire',
    3: 'smoke',
    4: 'explosion',
    5: 'riot',
    6: 'aggressive_behavior',
    7: 'weapon'
}

# Fine-tuned exam-cheating detector (srijannn/aiproctor-yolo-detector,
# YOLOv8n: cell_phone/book/paper_notes/calculator/secondary_screen) —
# bundled weights beat the COCO phone-detector placeholder.
EXAM_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               'weights', 'exam_best.pt')


def get_exam_monitoring_model():
    """
    Load exam cheating detection model.
    Prefers bundled fine-tuned weights; falls back to YOLOv5n COCO
    (person, cell phone, book, laptop) if missing.
    """
    model_name = EXAM_MODEL_PATH if os.path.exists(EXAM_MODEL_PATH) else 'yolov5n.pt'

    if model_name in _loaded_models:
        return _loaded_models[model_name]

    try:
        model = YOLO(model_name)
        _loaded_models[model_name] = model
        return model
    except Exception as e:
        return None

# Fine-tuned cigarette/smoking detector (basant18/Smoking-detection-YOLO26s,
# mAP@50 0.88) — bundled weights beat the COCO person-detector placeholder.
SMOKING_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  'weights', 'smoking_best.pt')


def get_smoking_detection_model():
    """
    Load the smoking-detection model.
    Prefers the bundled fine-tuned weights (real cigarette detection);
    falls back to base YOLOv8n COCO weights if missing.
    """
    model_name = SMOKING_MODEL_PATH if os.path.exists(SMOKING_MODEL_PATH) else 'yolov8n.pt'

    if model_name in _loaded_models:
        return _loaded_models[model_name]

    try:
        model = YOLO(model_name)
        _loaded_models[model_name] = model
        return model
    except Exception as e:
        return None

# Fine-tuned construction-hazard detector (architchitte/Construction-Hazard-
# Detection, YOLO26: NO-Hardhat/NO-Mask/NO-Safety Vest/Machinery/...) —
# bundled weights beat the COCO vehicle-detector placeholder.
DANGER_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 'weights', 'danger_best.pt')

# Fine-tuned violence detector (siwon23/violence-detection-yolov8,
# classes violence/non-violence — far fewer false positives than the
# single-class YOLOv26 model, which fired 0.9 on plain portraits)
# + fire/smoke detector (e1250/safety_detection) for critical danger.
VIOLENCE_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   'weights', 'violence_best.pt')
FIRESMOKE_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    'weights', 'firesmoke_best.pt')


def get_danger_detection_model():
    """
    Load hazard detection model.
    Prefers bundled fine-tuned construction-hazard weights; falls back to
    YOLO11n COCO if missing.
    """
    model_name = DANGER_MODEL_PATH if os.path.exists(DANGER_MODEL_PATH) else 'yolo11n.pt'

    if model_name in _loaded_models:
        return _loaded_models[model_name]

    try:
        model = YOLO(model_name)
        _loaded_models[model_name] = model
        return model
    except Exception as e:
        return None

# Class names that count as real hazards in the fine-tuned model output.
_HAZARD_NAME_TOKENS = ('no-hardhat', 'no-mask', 'no-safety', 'no hardhat',
                       'no mask', 'no safety', 'machinery', 'forklift',
                       'utility pole', 'excavator', 'crane')

def get_critical_danger_model():
    """
    Load critical-danger (violence) model.
    Prefers bundled fine-tuned violence weights; falls back to YOLOv8n COCO.
    Also warms the fire/smoke add-on model when present.
    """
    model_name = VIOLENCE_MODEL_PATH if os.path.exists(VIOLENCE_MODEL_PATH) else 'yolov8n.pt'

    if model_name in _loaded_models:
        model = _loaded_models[model_name]
    else:
        try:
            model = YOLO(model_name)
            _loaded_models[model_name] = model
        except Exception as e:
            model = None

    # Warm the fire/smoke companion model (cheap once cached)
    if os.path.exists(FIRESMOKE_MODEL_PATH):
        get_firesmoke_model()
    return model


def get_firesmoke_model():
    """Load the bundled fire/smoke detector; None when weights are absent."""
    if not os.path.exists(FIRESMOKE_MODEL_PATH):
        return None
    if FIRESMOKE_MODEL_PATH in _loaded_models:
        return _loaded_models[FIRESMOKE_MODEL_PATH]
    try:
        model = YOLO(FIRESMOKE_MODEL_PATH)
        _loaded_models[FIRESMOKE_MODEL_PATH] = model
        return model
    except Exception:
        return None

def detect_exam_cheating(image_path_or_array):
    """
    Detect cheating objects in exam using pre-trained YOLO model
    
    Args:
        image_path_or_array: Path to image file or numpy array
    
    Returns:
        dict: Detection results including cheating objects
    """
    custom = _custom_detections('exam', image_path_or_array)
    if custom is not None:
        return {
            'success': True,
            'detections': custom,
            'cheating_objects': [dict(d, is_cheating_risk=True) for d in custom],
            'person_count': sum(1 for d in custom if d['class'] == 'person'),
            'cheating_risk_count': len(custom),
            'has_cheating': len(custom) > 0,
            'model': 'custom',
        }

    model = get_exam_monitoring_model()
    if not model:
        return {'error': 'Model not loaded'}

    try:
        # Run inference
        results = model(image_path_or_array, verbose=False)
        
        # Parse results — match on class names so both the bundled
        # fine-tuned model (cell_phone, book, paper_notes, calculator,
        # secondary_screen) and the COCO fallback (cell phone, book,
        # laptop) work correctly.
        cheating_tokens = ('phone', 'book', 'paper', 'note', 'calculator',
                           'screen', 'laptop', 'cheat', 'device', 'tv',
                           'television', 'headphone', 'earphone')
        detections = []
        cheating_objects = []

        for result in results:
            boxes = result.boxes
            for box in boxes:
                cls_id = int(box.cls[0])
                conf = float(box.conf[0])
                xyxy = box.xyxy[0].tolist()

                class_name = _class_name(model, cls_id)
                lname = class_name.lower()

                if any(tok in lname for tok in cheating_tokens) and conf > 0.25:
                    cheating_objects.append({
                        'class': class_name,
                        'confidence': conf,
                        'bbox': xyxy,
                        'is_cheating_risk': True
                    })
                elif lname == 'person' and conf > 0.5:  # Person
                    detections.append({
                        'class': class_name,
                        'confidence': conf,
                        'bbox': xyxy,
                        'is_cheating_risk': False
                    })

        return {
            'success': True,
            'detections': detections,
            'cheating_objects': cheating_objects,
            'person_count': len(detections),
            'cheating_risk_count': len(cheating_objects),
            'has_cheating': len(cheating_objects) > 0,
            'model': 'custom' if os.path.exists(EXAM_MODEL_PATH) else 'base'
        }
    except Exception as e:
        return {'error': str(e)}

def detect_smoking(image_path_or_array):
    """
    Detect smoking in an image using pre-trained YOLO model

    Args:
        image_path_or_array: Path to image file or numpy array

    Returns:
        dict: Detection results
    """
    custom = _custom_detections('smoking', image_path_or_array)
    if custom is not None:
        return {
            'success': True,
            'detections': custom,
            'count': len(custom),
            'model': 'custom',
        }

    model = get_smoking_detection_model()
    if not model:
        return {'error': 'Model not loaded'}

    try:
        # Run inference
        results = model(image_path_or_array, verbose=False)

        # Parse results — the bundled model is a real cigarette detector;
        # the COCO fallback only sees 'person'. Match on class names so
        # both work.
        detections = []
        person_count = 0
        smoking_tokens = ('cigarette', 'cigar', 'smoke', 'smoking', 'vape', 'hookah')
        for result in results:
            boxes = result.boxes
            for box in boxes:
                cls_id = int(box.cls[0])
                conf = float(box.conf[0])
                xyxy = box.xyxy[0].tolist()
                class_name = _class_name(model, cls_id)
                lname = class_name.lower()

                if any(tok in lname for tok in smoking_tokens) and conf > 0.25:
                    detections.append({
                        'class': class_name,
                        'confidence': conf,
                        'bbox': xyxy
                    })
                elif lname == 'person' and conf > 0.3:
                    person_count += 1

        return {
            'success': True,
            'detections': detections,
            'count': len(detections),
            'person_count': person_count,
            'model': 'custom' if os.path.exists(SMOKING_MODEL_PATH) else 'base'
        }
    except Exception as e:
        return {'error': str(e)}

def detect_danger(image_path_or_array):
    """
    Detect hazards and dangers in an image using pre-trained YOLO model

    Args:
        image_path_or_array: Path to image file or numpy array

    Returns:
        dict: Detection results including hazard objects
    """
    custom = _custom_detections('danger', image_path_or_array)
    if custom is not None:
        hazards = [dict(d, is_hazard=True) for d in custom]
        return {
            'success': True,
            'detections': custom,
            'hazard_objects': hazards,
            'hazard_count': len(hazards),
            'has_danger': len(hazards) > 0,
            'model': 'custom',
        }

    model = get_danger_detection_model()
    if not model:
        return {'error': 'Model not loaded'}

    try:
        # Run inference
        results = model(image_path_or_array, verbose=False)

        # Parse results — match on class names so both the bundled
        # construction-hazard model (NO-Hardhat, NO-Mask, Machinery, ...)
        # and the COCO fallback (vehicles near workers) work.
        detections = []
        hazard_objects = []
        bundled = os.path.exists(DANGER_MODEL_PATH)

        # First pass: collect boxes + whether a worker is present.
        boxes_out = []
        person_found = False
        for result in results:
            for box in result.boxes:
                cls_id = int(box.cls[0])
                conf = float(box.conf[0])
                xyxy = box.xyxy[0].tolist()
                class_name = _class_name(model, cls_id)
                lname = class_name.lower()
                if lname == 'person' or cls_id == 0:
                    person_found = True
                boxes_out.append((class_name, lname, cls_id, conf, xyxy))

        for class_name, lname, cls_id, conf, xyxy in boxes_out:
            if bundled:
                # Two tiers: PPE violations (NO-*) are hazards anywhere;
                # machinery/poles only matter near a worker — the model
                # hallucinates 'machinery' on suits and portraits.
                unconditional = any(tok in lname for tok in _HAZARD_NAME_TOKENS
                                    if tok.startswith('no'))
                contextual = (not unconditional and person_found
                              and any(tok in lname for tok in _HAZARD_NAME_TOKENS))
                is_hazard = (unconditional or contextual) and conf > 0.25
            else:
                # COCO fallback: vehicles are treated as hazards
                is_hazard = cls_id in [2, 3, 5, 7] and conf > 0.5

            hazard_info = {
                'class': class_name,
                'confidence': conf,
                'bbox': xyxy,
                'is_hazard': is_hazard
            }
            if lname == 'person' or cls_id == 0:
                detections.append(dict(hazard_info, is_hazard=False))
            else:
                detections.append(hazard_info)
                if is_hazard:
                    hazard_objects.append(hazard_info)

        return {
            'success': True,
            'detections': detections,
            'hazard_objects': hazard_objects,
            'hazard_count': len(hazard_objects),
            'has_danger': len(hazard_objects) > 0,
            'model': 'custom' if bundled else 'base'
        }
    except Exception as e:
        return {'error': str(e)}

def detect_critical_danger(image_path_or_array):
    """
    Detect critical dangers (violence, fire, explosion, riots) using pre-trained YOLO model

    Args:
        image_path_or_array: Path to image file or numpy array

    Returns:
        dict: Detection results including critical danger objects
    """
    custom = _custom_detections('critical', image_path_or_array)
    if custom is not None:
        critical = [dict(d, is_critical_danger=True) for d in custom]
        return {
            'success': True,
            'detections': custom,
            'critical_danger_objects': critical,
            'critical_danger_count': len(critical),
            'has_critical_danger': len(critical) > 0,
            'person_count': 0,
            'model': 'custom',
        }

    # Run the violence model plus the fire/smoke companion (when bundled)
    models = [m for m in (get_critical_danger_model(), get_firesmoke_model())
              if m is not None]
    if not models:
        return {'error': 'Model not loaded'}

    try:
        # Class names that indicate critical danger across the bundled
        # models (Violence, Fire, Smoke, ...) and the COCO fallback
        # (knife, gun, ...).
        critical_tokens = ('violence', 'fight', 'fire', 'smoke', 'flame',
                           'explosion', 'weapon', 'knife', 'gun', 'riot')
        bundled = os.path.exists(VIOLENCE_MODEL_PATH)

        detections = []
        critical_danger_objects = []
        person_count = 0

        for model in models:
            results = model(image_path_or_array, verbose=False)
            for result in results:
                boxes = result.boxes
                for box in boxes:
                    cls_id = int(box.cls[0])
                    conf = float(box.conf[0])
                    xyxy = box.xyxy[0].tolist()
                    class_name = _class_name(model, cls_id)
                    lname = class_name.lower()

                    # 'non-violence' must not match the 'violence' token
                    negated = lname.startswith(('non', 'no-'))
                    is_critical = (not negated and conf > (0.4 if bundled else 0.25)
                                   and any(tok in lname for tok in critical_tokens))
                    danger_info = {
                        'class': class_name,
                        'confidence': conf,
                        'bbox': xyxy,
                        'is_critical_danger': is_critical
                    }
                    detections.append(danger_info)
                    if is_critical:
                        critical_danger_objects.append(danger_info)
                    if lname == 'person':
                        person_count += 1

        # COCO-fallback heuristic only: 2+ persons may indicate a fight.
        # Disabled for bundled models — the violence detector decides.
        if not bundled and person_count >= 2:
            critical_danger_objects.append({
                'class': 'potential_fight_or_riot',
                'confidence': min(0.95, 0.5 + person_count * 0.15),
                'bbox': [],
                'is_critical_danger': True,
                'person_count': person_count
            })

        return {
            'success': True,
            'detections': detections,
            'critical_danger_objects': critical_danger_objects,
            'critical_danger_count': len(critical_danger_objects),
            'has_critical_danger': len(critical_danger_objects) > 0,
            'person_count': person_count,
            'model': 'custom' if bundled else 'base'
        }
    except Exception as e:
        return {'error': str(e)}

def predict_from_image_file(image_path, model_type='exam'):
    """
    Make prediction from image file path

    Args:
        image_path: Path to image file
        model_type: 'exam' for cheating detection, 'smoking' for smoking detection, 'danger' for hazard detection, 'critical' for critical danger detection
    """
    if not os.path.exists(image_path):
        return {'error': 'Image file not found'}

    if model_type == 'exam':
        return detect_exam_cheating(image_path)
    elif model_type == 'danger':
        return detect_danger(image_path)
    elif model_type == 'critical':
        return detect_critical_danger(image_path)
    elif model_type == 'smoking':
        return detect_smoking(image_path)
    return {'error': f'Unknown model_type: {model_type}'}

def predict_from_image_array(image_array, model_type='exam'):
    """
    Make prediction from numpy array

    Args:
        image_array: numpy array of image
        model_type: 'exam' for cheating detection, 'smoking' for smoking detection, 'danger' for hazard detection, 'critical' for critical danger detection
    """
    if model_type == 'exam':
        return detect_exam_cheating(image_array)
    elif model_type == 'danger':
        return detect_danger(image_array)
    elif model_type == 'critical':
        return detect_critical_danger(image_array)
    elif model_type == 'smoking':
        return detect_smoking(image_array)
    return {'error': f'Unknown model_type: {model_type}'}
