"""
Monitoring System Views - AI Training and Inference
"""
import os
import sys
import json
import subprocess
import threading
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework import status
from users.permissions import IsSuperAdmin
from .throttles import MonitoringRateThrottle
from .models import TrainingSession, TrainedModel, MonitoringEvent

# Configuration
_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASET_PATH = os.environ.get('DATASET_PATH', os.path.join(_BACKEND_DIR, 'dataset'))
TRAINING_SCRIPT = os.path.join(_BACKEND_DIR, 'train_monitoring_model.py')
LOG_FILE = os.path.join(DATASET_PATH, 'training_log.json')
MODEL_SAVE_PATH = os.path.join(DATASET_PATH, 'trained_model')

# Ensure dataset directory exists — must never crash at import time
# (the default used to be '/app/dataset', which fails on Windows/local dev).
try:
    os.makedirs(DATASET_PATH, exist_ok=True)
    os.makedirs(MODEL_SAVE_PATH, exist_ok=True)
except OSError:
    pass

# Global training state
training_status = {
    'is_training': False,
    'progress': 0,
    'current_stage': '',
    'logs': [],
    'error': None,
    'session_id': None
}

# Live subprocess handle so stop_training can actually kill it
# (previously "stop" only flipped a flag while training kept running).
training_process = None

# Guards the alerts_log.json read-modify-write cycle — concurrent camera
# frames can fire save_alert simultaneously and corrupt the JSON file.
_alerts_lock = threading.Lock()

# run_training kills the subprocess after 3600s; give it a small margin.
TRAINING_TIMEOUT_SECONDS = 3700


def _reap_stale_session(session):
    """Fail/stop a 'running' session that nothing is actually training.

    A server restart (or a dead worker thread) leaves TrainingSession rows
    stuck at 'running' forever — which then blocks every future
    start_training with 'already in progress' and polls the UI endlessly.
    """
    if session.status != 'running':
        return False
    from datetime import timedelta
    live = (training_status.get('is_training')
            and training_status.get('session_id') == session.id)
    stale = (timezone.now() - session.started_at
             > timedelta(seconds=TRAINING_TIMEOUT_SECONDS))
    if live and not stale:
        return False
    session.status = 'failed' if stale else 'stopped'
    session.error_message = ('Training timed out' if stale
                             else 'Training process lost (server restart?)')
    session.current_stage = session.error_message
    session.completed_at = timezone.now()
    session.save()
    return True

def get_training_status():
    """Get current training status from log file"""
    if os.path.exists(LOG_FILE):
        try:
            with open(LOG_FILE, 'r', encoding='utf-8') as f:
                log_data = json.load(f)
                logs = log_data.get('logs', [])
                if logs:
                    last_log = logs[-1]
                    return {
                        'is_training': training_status['is_training'],
                        'progress': training_status['progress'],
                        'current_stage': last_log.get('message', ''),
                        'logs': logs[-10:],  # Last 10 logs
                        'error': training_status['error']
                    }
        except Exception as e:
            pass  # Silently handle log file errors

    return training_status

def run_training(session_id, dataset_path, model_save_path):
    """Run training in background thread"""
    global training_status
    training_status['is_training'] = True
    training_status['progress'] = 0
    training_status['current_stage'] = 'Starting training...'
    training_status['error'] = None

    session = None
    try:
        # Update session status
        session = TrainingSession.objects.get(id=session_id)
        session.status = 'running'
        session.current_stage = 'Starting training...'
        session.save()

        # Check if dataset has images
        def count_images(directory):
            if not os.path.exists(directory):
                return 0
            count = 0
            for root, dirs, files in os.walk(directory):
                count += len([f for f in files if f.lower().endswith(('.jpg', '.jpeg', '.png'))])
            return count

        total_images = count_images(dataset_path)
        if total_images == 0:
            training_status['error'] = 'Dataset is empty. No training images found.'
            training_status['current_stage'] = 'Training failed (empty dataset)'
            session.status = 'failed'
            session.error_message = 'Dataset is empty. Please upload training images first.'
            session.completed_at = timezone.now()
            session.save()
            return

        # Create model save directory if it doesn't exist
        os.makedirs(model_save_path, exist_ok=True)

        # Run the training script with custom dataset path.
        # Popen (not run) so stop_training can terminate the real process.
        global training_process
        training_process = subprocess.Popen(
            [sys.executable, TRAINING_SCRIPT, '--dataset', dataset_path, '--output', model_save_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8'
        )
        try:
            stdout, stderr = training_process.communicate(timeout=3600)
            returncode = training_process.returncode
        except subprocess.TimeoutExpired:
            training_process.kill()
            training_process.communicate()
            raise
        finally:
            training_process = None

        if returncode == 0:
            # Pick up metrics/weights written by train_monitoring_model.py
            report_path = os.path.join(model_save_path, 'results.json')
            accuracy = None
            weights_path = None
            if os.path.exists(report_path):
                try:
                    with open(report_path, 'r', encoding='utf-8') as f:
                        report = json.load(f)
                    top1 = report.get('top1_accuracy')
                    if top1 is not None:
                        accuracy = round(float(top1) * 100, 2)
                    weights_path = report.get('weights')
                except Exception:
                    pass
            if session.model is not None:
                if accuracy is not None:
                    session.model.accuracy = accuracy
                if weights_path:
                    session.model.training_log_path = weights_path
                session.model.save()

            training_status['progress'] = 100
            training_status['current_stage'] = 'Training completed successfully'
            session.progress = 100
            session.status = 'completed'
            session.current_stage = 'Training completed successfully'
            session.completed_at = timezone.now()
            session.save()
        else:
            training_status['error'] = stderr
            training_status['current_stage'] = 'Training failed'
            session.status = 'failed'
            session.error_message = stderr
            session.completed_at = timezone.now()
            session.save()

    except subprocess.TimeoutExpired:
        training_status['error'] = 'Training timed out'
        training_status['current_stage'] = 'Training failed (timeout)'
        if session is not None:
            session.status = 'failed'
            session.error_message = 'Training timed out'
            session.completed_at = timezone.now()
            session.save()
    except Exception as e:
        training_status['error'] = str(e)
        training_status['current_stage'] = 'Training failed (error)'
        if session is not None:
            session.status = 'failed'
            session.error_message = str(e)
            session.completed_at = timezone.now()
            session.save()
    finally:
        training_status['is_training'] = False

@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def start_training(request):
    """Start AI model training — super admin only (spawns a subprocess)."""
    global training_status

    # Check if there's a running session in the database — reap orphans first
    running_session = TrainingSession.objects.filter(status='running').first()
    if running_session and _reap_stale_session(running_session):
        running_session = None
    if running_session:
        return Response({
            'error': 'Training is already in progress'
        }, status=status.HTTP_400_BAD_REQUEST)

    # Get model name and dataset path from request
    model_name = request.data.get('model_name', 'Smoking Detection Model')
    custom_dataset_path = request.data.get('dataset_path')

    # Use custom dataset path if provided, otherwise use default — but
    # confine it to the backend directory (no arbitrary FS access).
    dataset_path = DATASET_PATH
    if custom_dataset_path:
        candidate = os.path.realpath(str(custom_dataset_path))
        try:
            inside = os.path.commonpath(
                [candidate, os.path.realpath(_BACKEND_DIR)]) == os.path.realpath(_BACKEND_DIR)
        except ValueError:
            inside = False  # different drive on Windows
        if not inside:
            return Response({'error': 'dataset_path must be inside the backend directory'},
                            status=status.HTTP_400_BAD_REQUEST)
        dataset_path = candidate

    # Check if dataset exists
    if not os.path.exists(dataset_path):
        return Response({
            'error': f'Dataset path not found: {dataset_path}'
        }, status=status.HTTP_404_NOT_FOUND)

    # Sanitize model name — it becomes a directory name (no traversal).
    import re
    safe_name = re.sub(r'[^\w\- ]', '_', str(model_name)).strip() or 'model'

    # Create model save path based on model name
    model_save_path = os.path.join(os.path.dirname(DATASET_PATH), f'trained_models/{safe_name.replace(" ", "_")}')

    # Create trained model record
    trained_model = TrainedModel.objects.create(
        name=safe_name,
        version='1.0',
        accuracy=0.0,
        model_path=model_save_path
    )

    # Create training session
    session = TrainingSession.objects.create(
        model=trained_model,
        status='running',
        progress=0,
        current_stage='Starting training...'
    )

    training_status['session_id'] = session.id
    training_status['is_training'] = True

    # Start training in background thread with custom dataset path
    thread = threading.Thread(target=run_training, args=(session.id, dataset_path, model_save_path))
    thread.daemon = True
    thread.start()

    return Response({
        'message': 'Training started',
        'dataset_path': dataset_path,
        'model_save_path': model_save_path,
        'session_id': session.id,
        'model_name': model_name
    })

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_training_progress(request):
    """Get training progress"""
    status_data = get_training_status()
    return Response(status_data)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_training_session(request, session_id):
    """Get specific training session details"""
    try:
        session = TrainingSession.objects.get(id=session_id)
        _reap_stale_session(session)  # self-heal orphaned 'running' rows
        return Response({
            'id': session.id,
            'status': session.status,
            'progress': session.progress,
            'current_step': session.current_stage,
            'error_message': session.error_message,
            'started_at': session.started_at.isoformat(),
            'completed_at': session.completed_at.isoformat() if session.completed_at else None
        })
    except TrainingSession.DoesNotExist:
        return Response({
            'error': 'Training session not found'
        }, status=status.HTTP_404_NOT_FOUND)

@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def stop_training(request):
    """Stop training — kills the running subprocess, not just a flag."""
    global training_status, training_process

    # Stop any running session in database
    running_session = TrainingSession.objects.filter(status='running').first()
    if running_session:
        running_session.status = 'stopped'
        running_session.current_stage = 'Training stopped by user'
        running_session.completed_at = timezone.now()
        running_session.save()

    # Actually terminate the subprocess if it is alive
    if training_process is not None and training_process.poll() is None:
        try:
            training_process.terminate()
            training_process.wait(timeout=10)
        except Exception:
            try:
                training_process.kill()
            except Exception:
                pass

    training_status['is_training'] = False
    training_status['current_stage'] = 'Training stopped by user'

    return Response({
        'message': 'Training stop requested'
    })

@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def reset_training(request):
    """Reset stuck training sessions (admin only)"""
    global training_status, training_process

    # Kill a live subprocess too — otherwise it keeps running after reset
    if training_process is not None and training_process.poll() is None:
        try:
            training_process.terminate()
        except Exception:
            pass

    # Reset all running sessions to stopped
    TrainingSession.objects.filter(status='running').update(status='stopped')

    training_status['is_training'] = False
    training_status['progress'] = 0
    training_status['current_stage'] = ''
    training_status['error'] = None
    training_status['session_id'] = None

    return Response({
        'message': 'Training status reset'
    })

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_dataset_info(request):
    """Get dataset information"""
    try:
        info = {
            'dataset_path': DATASET_PATH,
            'exists': os.path.exists(DATASET_PATH),
            'folders': {}
        }

        if info['exists']:
            for folder in ['training_data', 'validation_data', 'testing_data']:
                folder_path = os.path.join(DATASET_PATH, folder)
                if os.path.exists(folder_path):
                    subfolders = {}
                    for subfolder in os.listdir(folder_path):
                        subfolder_path = os.path.join(folder_path, subfolder)
                        if os.path.isdir(subfolder_path):
                            image_count = len([f for f in os.listdir(subfolder_path)
                                           if f.lower().endswith(('.jpg', '.jpeg', '.png'))])
                            subfolders[subfolder] = image_count
                    info['folders'][folder] = subfolders

        return Response(info)
    except Exception as e:
        return Response({
            'error': str(e)
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

# Face-sample vector cache — predict runs every few seconds during camera
# monitoring; re-reading + re-parsing every FaceSample JSON embedding from
# the DB each time is wasted work. Samples change rarely, so cache the
# decoded vectors for 60s and match in memory.
_face_vec_cache = {'ts': 0.0, 'rows': None}
_FACE_CACHE_TTL = 60.0


def _face_rows():
    """[(vector, person, sample_id, pose)] — refreshed every 60s."""
    import time
    now = time.time()
    if _face_vec_cache['rows'] is not None and now - _face_vec_cache['ts'] < _FACE_CACHE_TTL:
        return _face_vec_cache['rows']
    from users.models import FaceSample
    from users.face_matching import _as_vector, REQUIRE_VERIFIED
    rows = []
    qs = FaceSample.objects.select_related('profile__person').all()
    if REQUIRE_VERIFIED:
        qs = qs.filter(profile__is_verified=True)
    for s in qs.iterator():
        vec = _as_vector(s.embedding)
        if vec is not None:
            rows.append((vec, s.profile.person, s.pk, s.pose))
    _face_vec_cache['rows'] = rows
    _face_vec_cache['ts'] = now
    return rows


def _match_cached(query):
    """1:N match against the cached vectors — mirrors face_matching._score_pair."""
    import numpy as np
    from users.face_matching import (COSINE_THRESHOLD, EUCLIDEAN_THRESHOLD,
                                     _as_vector)
    query = _as_vector(query)
    if query is None:
        return {'matched': False, 'reason': 'embedding غير صالح'}
    best = None
    for vec, person, sample_id, pose in _face_rows():
        if vec.size != query.size:
            continue
        if query.size == 512:
            q = query / max(np.linalg.norm(query), 1e-9)
            s = vec / max(np.linalg.norm(vec), 1e-9)
            similarity = float(np.dot(q, s))
            matched, distance = similarity >= COSINE_THRESHOLD, round(1.0 - similarity, 4)
            metric = 'cosine'
        elif query.size == 128:
            distance = float(np.linalg.norm(query - vec))
            matched, similarity, metric = distance < EUCLIDEAN_THRESHOLD, None, 'euclidean'
        else:
            continue
        key = distance if distance is not None else float('inf')
        if best is None or key < best['distance']:
            best = {'matched': matched, 'person': person, 'distance': distance,
                    'similarity': similarity, 'metric': metric,
                    'sample_id': sample_id, 'pose': pose}
    if best is None:
        return {'matched': False, 'reason': 'لا توجد عينات وجوه مسجلة'}
    if not best['matched']:
        return {'matched': False, 'reason': 'وجه غير معروف',
                'distance': best['distance'], 'similarity': best['similarity']}
    return best


def _face_check(image_path):
    """Detect + identify the primary face in an analyzed frame.

    Returns {'face_detected': bool, 'persons': [...]} — persons entries are
    registered users (matched against FaceSample embeddings) or an
    'unregistered' marker. Never raises: monitoring must not break because
    the face engine failed.
    """
    try:
        with open(image_path, 'rb') as f:
            image_bytes = f.read()
        from users.face_engine import analyze_frame

        res = analyze_frame(image_bytes)
        if not res.get('face_detected') or not res.get('embedding'):
            return {'face_detected': False, 'persons': []}

        match = _match_cached(res['embedding'])
        person = match.get('person')
        info = {
            'similarity': match.get('similarity'),
            'metric': match.get('metric'),
            'reason': match.get('reason'),
        }
        if match.get('matched') and person is not None:
            return {'face_detected': True, 'persons': [{
                'person_id': person.id,
                'name': person.name,
                'user_type': person.user_type,
                'user_type_display': person.get_user_type_display(),
                'registered': True,
                **info,
            }]}
        return {'face_detected': True, 'persons': [{
            'registered': False,
            'name': None,
            **info,
        }]}
    except Exception:
        return {'face_detected': False, 'persons': []}


def _event_status(model_type, result):
    """Map a predict result to a MonitoringEvent status."""
    if 'error' in result:
        return MonitoringEvent.Status.ERROR
    if (result.get('has_cheating') or result.get('has_danger')
            or result.get('has_critical_danger')):
        return MonitoringEvent.Status.ABNORMAL
    # smoking reports 'count'/'detections' rather than a has_* flag
    if model_type == 'smoking' and (result.get('count') or result.get('detections')):
        return MonitoringEvent.Status.ABNORMAL
    return MonitoringEvent.Status.NORMAL


def _detection_summary(result, limit=10):
    """Flatten whichever detection list the model type produced."""
    items = []
    for key in ('cheating_objects', 'hazard_objects',
                'critical_danger_objects', 'detections'):
        for d in result.get(key) or []:
            items.append({
                'class': d.get('class'),
                'confidence': d.get('confidence'),
            })
    best = {}
    for it in items:
        cls = it.get('class')
        conf = it.get('confidence') or 0
        if cls and conf > best.get(cls, -1):
            best[cls] = conf
    top = sorted(({'class': c, 'confidence': round(v, 4)}
                  for c, v in best.items()),
                 key=lambda x: x['confidence'], reverse=True)
    return top[:limit]


def _save_monitoring_event(request, model_type, result):
    """Persist one MonitoringEvent row; prune old rows occasionally."""
    try:
        detections = _detection_summary(result)
        persons = result.get('persons') or []
        confs = [d['confidence'] for d in detections if d.get('confidence') is not None]
        MonitoringEvent.objects.create(
            model_type=model_type,
            status=_event_status(model_type, result),
            detections=detections,
            persons=persons,
            face_detected=bool(result.get('face_detected')),
            user=getattr(request, 'user', None),
            confidence=max(confs) if confs else None,
        )
        # Keep the table bounded — probabilistic prune (~1 in 20 events).
        import random
        if random.random() < 0.05:
            from datetime import timedelta
            cutoff = timezone.now() - timedelta(days=7)
            MonitoringEvent.objects.filter(created_at__lt=cutoff).delete()
    except Exception:
        pass  # logging must never break inference


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def monitoring_events(request):
    """Recent monitoring events — the system's activity report."""
    qs = MonitoringEvent.objects.all()
    model_type = request.query_params.get('model_type')
    if model_type in ('exam', 'smoking', 'danger', 'critical'):
        qs = qs.filter(model_type=model_type)
    try:
        limit = min(max(int(request.query_params.get('limit', 100)), 1), 500)
    except (TypeError, ValueError):
        limit = 100
    events = qs[:limit]
    return Response({
        'events': [{
            'id': e.id,
            'model_type': e.model_type,
            'status': e.status,
            'detections': e.detections,
            'persons': e.persons,
            'face_detected': e.face_detected,
            'user': e.user.name if e.user else None,
            'confidence': e.confidence,
            'created_at': e.created_at.isoformat(),
        } for e in events],
        'total': qs.count(),
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def monitoring_health(request):
    """Report readiness of each monitoring model (exam/smoking/danger/critical)."""
    from .pretrained_models import model_health
    return Response({'success': True, 'models': model_health()})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
@throttle_classes([MonitoringRateThrottle])
def predict_image(request):
    """Predict using pre-trained YOLO model - handles both images and videos"""
    from .pretrained_models import predict_from_image_file, model_health
    from django.core.files.uploadedfile import InMemoryUploadedFile

    # Check if model is ready before processing
    health = model_health()
    model_type = request.data.get('model_type', 'exam')
    if model_type in health and not health[model_type].get('ready', False):
        return Response({
            'error': 'Model not ready yet. Models are loading in the background. Please try again in a few seconds.',
            'health': health
        }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

    if 'image' not in request.FILES:
        return Response({'error': 'No image file provided'}, status=status.HTTP_400_BAD_REQUEST)

    image_file = request.FILES['image']
    # Cap upload size — predict writes the whole file to temp disk and runs
    # cv2/YOLO on it; an unbounded upload is a cheap DoS vector.
    if image_file.size and image_file.size > 50 * 1024 * 1024:
        return Response({'error': 'File too large (max 50MB)'},
                        status=status.HTTP_400_BAD_REQUEST)
    model_type = request.data.get('model_type', 'exam')  # 'exam', 'smoking', 'danger', or 'critical'
    if model_type not in ('exam', 'smoking', 'danger', 'critical'):
        return Response({'error': f'Unknown model_type: {model_type}'}, status=status.HTTP_400_BAD_REQUEST)

    # Check if file is a video based on content type or extension
    file_type = image_file.content_type if hasattr(image_file, 'content_type') else ''
    file_name = image_file.name.lower()
    is_video = file_type.startswith('video/') or file_name.endswith(('.mp4', '.avi', '.mov', '.mkv', '.webm'))

    # Save temporary file — keep the real extension so cv2/YOLO pick the
    # right decoder (a PNG saved as .jpg can fail to decode).
    import tempfile
    if is_video:
        suffix = os.path.splitext(file_name)[1] or '.mp4'
    else:
        suffix = os.path.splitext(file_name)[1] or '.jpg'
        if suffix.lower() not in ('.jpg', '.jpeg', '.png', '.bmp', '.webp'):
            suffix = '.jpg'
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
        for chunk in image_file.chunks():
            temp_file.write(chunk)
        temp_path = temp_file.name

    frame_path = None
    try:
        if is_video:
            # Process video - extract first frame for analysis
            import cv2
            cap = cv2.VideoCapture(temp_path)
            if not cap.isOpened():
                return Response({'error': 'Could not open video file'}, status=status.HTTP_400_BAD_REQUEST)

            ret, frame = cap.read()
            cap.release()

            if not ret:
                return Response({'error': 'Could not read video frame'}, status=status.HTTP_400_BAD_REQUEST)

            # Save frame as temporary image
            frame_path = os.path.splitext(temp_path)[0] + '_frame.jpg'
            cv2.imwrite(frame_path, frame)

            # Analyze the frame
            result = predict_from_image_file(frame_path, model_type)

            # Add video metadata to result
            result['file_type'] = 'video'
            result['message'] = 'Video analyzed using first frame'
        else:
            # Process image
            result = predict_from_image_file(temp_path, model_type)
            result['file_type'] = 'image'

        # Face check + activity logging on the analyzed frame — the
        # monitoring system's "who is this and what are they doing" report.
        analysis_path = frame_path if is_video else temp_path
        face_info = _face_check(analysis_path)
        result['face_detected'] = face_info['face_detected']
        result['persons'] = face_info['persons']

        # Exam-cheating alerts require a cheater: object detectors
        # hallucinate phones/laptops on plain backgrounds (empty
        # classrooms, landscapes). No face in frame → suppress the alert.
        # Fire/smoke/danger detections are NOT gated — they don't need one.
        if (model_type == 'exam' and not face_info['face_detected']
                and result.get('has_cheating')):
            result['has_cheating'] = False
            result['cheating_risk_count'] = 0
            result['cheating_objects'] = []

        _save_monitoring_event(request, model_type, result)

        return Response(result)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)
        if frame_path and os.path.exists(frame_path):
            os.unlink(frame_path)


@api_view(['POST'])
@permission_classes([IsSuperAdmin])
def upload_training_image(request):
    """Upload a single training image to the dataset — super admin only."""
    import re

    if 'image' not in request.FILES:
        return Response({'error': 'No image file provided'}, status=status.HTTP_400_BAD_REQUEST)

    image_file = request.FILES['image']
    if image_file.size and image_file.size > 50 * 1024 * 1024:
        return Response({'error': 'File too large (max 50MB)'},
                        status=status.HTTP_400_BAD_REQUEST)
    category = request.data.get('category', 'training_data')
    label = request.data.get('label', 'unknown')

    # Whitelist the dataset split folders and sanitize label/filename —
    # raw request values used to allow path traversal outside DATASET_PATH.
    if category not in ('training_data', 'validation_data', 'testing_data'):
        return Response({'error': 'Invalid category'}, status=status.HTTP_400_BAD_REQUEST)
    label = re.sub(r'[^\w\-]', '_', str(label)).strip('._') or 'unknown'
    filename = os.path.basename(image_file.name or 'image.jpg')

    # Create category and label directories
    target_dir = os.path.join(DATASET_PATH, category, label)
    os.makedirs(target_dir, exist_ok=True)

    # Save the image
    file_path = os.path.join(target_dir, filename)
    with open(file_path, 'wb') as f:
        for chunk in image_file.chunks():
            f.write(chunk)

    return Response({
        'message': 'Image uploaded successfully',
        'path': file_path,
        'category': category,
        'label': label
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_monitoring_stats(request):
    """Get real monitoring statistics"""
    try:
        from django.utils import timezone
        from datetime import timedelta

        # "Active cameras" = distinct users who ran inference in the last
        # 15 minutes (browser cameras can't be counted server-side).
        from datetime import timedelta as _td
        active_cutoff = timezone.now() - _td(minutes=15)
        active_sessions = (MonitoringEvent.objects
                           .filter(created_at__gte=active_cutoff, user__isnull=False)
                           .values('user_id').distinct().count())

        # Abnormal events today = real alerts; total detections = sum of
        # per-event detection counts (table is bounded to ~7 days).
        today = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        events_today_qs = MonitoringEvent.objects.filter(created_at__gte=today)
        alerts_today = events_today_qs.filter(
            status=MonitoringEvent.Status.ABNORMAL).count()
        total_detections = sum(
            len(e.detections or [])
            for e in MonitoringEvent.objects.only('detections'))

        # Get trained models count + real average accuracy
        trained_models = TrainedModel.objects.filter(is_active=True)
        trained_models_count = trained_models.count()
        accuracies = [m.accuracy for m in trained_models if m.accuracy]
        model_accuracy = round(sum(accuracies) / len(accuracies), 1) if accuracies else None

        # Monitoring events today + face recognition outcomes
        events_today = events_today_qs
        recognized_today = sum(
            1 for e in events_today.only('persons')
            if any(p.get('registered') for p in (e.persons or [])))
        unknown_today = sum(
            1 for e in events_today.only('persons')
            if any(p.get('registered') is False for p in (e.persons or [])))

        # Get dataset info — api_view wrappers need the raw HttpRequest
        dataset_info = get_dataset_info(request._request)
        dataset_data = dataset_info.data if hasattr(dataset_info, 'data') else dataset_info

        return Response({
            'active_cameras': active_sessions,
            'alerts_today': alerts_today,
            'total_detections': total_detections,
            'trained_models': trained_models_count,
            'model_accuracy': model_accuracy,
            'events_today': events_today.count(),
            'faces_recognized_today': recognized_today,
            'faces_unknown_today': unknown_today,
            'dataset_info': dataset_data
        })
    except Exception as e:
        return Response({
            'error': str(e)
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def save_alert(request):
    """Save a monitoring alert to database"""
    try:
        from django.utils import timezone

        alert_type = str(request.data.get('alert_type', 'unknown'))[:50]
        message = str(request.data.get('message', ''))[:1000]
        try:
            confidence = min(1.0, max(0.0, float(request.data.get('confidence', 0.0))))
        except (TypeError, ValueError):
            confidence = 0.0
        monitoring_type = str(request.data.get('monitoring_type', 'general'))[:50]

        # For now, save to a simple log file (can be upgraded to Alert model later)
        log_entry = {
            'timestamp': timezone.now().isoformat(),
            'alert_type': alert_type,
            'message': message,
            'confidence': confidence,
            'monitoring_type': monitoring_type
        }

        # Save to alerts log file (locked: concurrent frames race otherwise)
        alerts_log_path = os.path.join(DATASET_PATH, 'alerts_log.json')
        with _alerts_lock:
            alerts = []

            if os.path.exists(alerts_log_path):
                try:
                    with open(alerts_log_path, 'r', encoding='utf-8') as f:
                        alerts = json.load(f)
                except Exception:
                    alerts = []

            alerts.append(log_entry)

            # Keep only last 1000 alerts
            if len(alerts) > 1000:
                alerts = alerts[-1000:]

            with open(alerts_log_path, 'w', encoding='utf-8') as f:
                json.dump(alerts, f, ensure_ascii=False, indent=2)

        return Response({
            'message': 'Alert saved successfully',
            'alert': log_entry
        })
    except Exception as e:
        return Response({
            'error': str(e)
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_alerts(request):
    """Get recent monitoring alerts"""
    try:
        alerts_log_path = os.path.join(DATASET_PATH, 'alerts_log.json')

        if not os.path.exists(alerts_log_path):
            return Response({
                'alerts': [],
                'total': 0
            })

        with open(alerts_log_path, 'r', encoding='utf-8') as f:
            alerts = json.load(f)

        # Get last 50 alerts
        recent_alerts = alerts[-50:] if len(alerts) > 50 else alerts

        return Response({
            'alerts': recent_alerts,
            'total': len(alerts)
        })
    except Exception as e:
        return Response({
            'error': str(e)
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def get_training_history(request):
    """Get training session history"""
    try:
        from django.utils import timezone
        from datetime import timedelta

        # Get last 10 training sessions
        sessions = TrainingSession.objects.all().order_by('-started_at')[:10]

        history = []
        for session in sessions:
            history.append({
                'id': session.id,
                'model_name': session.model.name if session.model else 'Unknown',
                'status': session.status,
                'progress': session.progress,
                'current_stage': session.current_stage,
                'started_at': session.started_at.isoformat() if session.started_at else None,
                'completed_at': session.completed_at.isoformat() if session.completed_at else None,
                'error_message': session.error_message
            })

        return Response({
            'history': history,
            'total': len(history)
        })
    except Exception as e:
        return Response({
            'error': str(e)
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
