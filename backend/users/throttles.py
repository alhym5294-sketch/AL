from rest_framework.throttling import UserRateThrottle


class FaceRateThrottle(UserRateThrottle):
    """Per-user rate limit for endpoints that run the face model server-side.

    Face endpoints are hit per video frame during capture/verification,
    so the limit must tolerate ~2fps bursts while still capping abuse."""
    rate = '120/minute'
    scope = 'face'
