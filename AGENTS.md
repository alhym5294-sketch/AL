# MUQ — Attendance & Monitoring System

Django 5.1 + DRF backend + vanilla JS frontend (face recognition via InsightFace buffalo_s, monitoring via Ultralytics YOLO).

## Layout
- `backend/` — Django project (`muq_system`), apps: `users`, `departments`, `attendance`, `monitoring`
- `frontend/` — static SPA (`HTML/`, `Js/`, `css/`, `vendor/`)
- `backend/static/` — **mirror copy** of frontend served by Django/WhiteNoise at `/static/`. Keep `frontend/` and `backend/static/` in sync when editing shared files (JS/HTML).

## Local run
```bash
# Backend (venv already at backend/venv, Python 3.14)
cd backend && venv/Scripts/python.exe manage.py runserver 8000 --noreload

# Frontend (no-cache static server on 58272)
cd frontend && python serve.py
```

## Accounts (local dev)
- `admin` / `admin123` (super admin)
- `muq` / `12345` (admin — weak password, local only)

## Verify
```bash
cd backend && venv/Scripts/python.exe manage.py check
curl http://localhost:8000/api/health/
# login -> JWT
curl -X POST http://localhost:8000/api/auth/login/ -H "Content-Type: application/json" -d '{"username":"admin","password":"admin123"}'
```

## Key endpoints
- `POST /api/auth/login/` — JWT login (throttled 5/min)
- `POST /api/face/embed/` — server-side face analysis (image -> 512-d embedding + pose + quality)
- `POST /api/face-recognition/verify|recognize/` — 1:1 / 1:N matching
- `POST /api/attendance/face-checkin/`, `/api/attendance/gate-operation/` — gate ops (trailing slash REQUIRED)
- `GET /api/schedule/today/`, `/api/attendance/face-summary/`, `/api/attendance/face-attempts/`
- `POST /api/monitoring/predict/` — `model_type`: exam|smoking|critical|danger
- `GET /api/monitoring/health/` — model readiness (warms models in background; poll until `ready:true`)

## Conventions / gotchas
- All DRF POST endpoints need trailing `/` (APPEND_SLASH breaks POST redirects).
- `db.*` (database.js) is a sync facade over async `api.*` with an in-memory cache; dashboards must `await db.ready` first.
- Face embeddings: 512-d cosine (buffalo_s, threshold `FACE_COSINE_THRESHOLD`) or legacy 128-d euclidean (`FACE_EUCLIDEAN_THRESHOLD`).
- Quality gate: `smartFace.verify/recognize` and gate endpoints reject frames with `quality.valid === false`.
- Monitoring "ready" status is real: page polls `/api/monitoring/health/` every 4s (cold model load ~2min, then instant).
- First `/api/monitoring/*` request pays ~50s lazy import of torch/ultralytics.
- SQLite + DEBUG=True is dev-only; production uses `DB_ENGINE=postgresql` + `DATABASE_URL`.

## Env (.env, see .env.example)
DEBUG, SECRET_KEY, ALLOWED_HOSTS, DB_ENGINE, CORS_*, CSRF_TRUSTED_ORIGINS, JWT_*_LIFETIME, API_PAGE_SIZE, FACE_*_THRESHOLD, ATTENDANCE_SESSION_HOURS, ATTENDANCE_LATE_GRACE_MINUTES, DATASET_PATH.
