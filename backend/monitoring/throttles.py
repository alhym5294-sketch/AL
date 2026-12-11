from rest_framework.throttling import UserRateThrottle


class MonitoringRateThrottle(UserRateThrottle):
    """Per-user rate limit for YOLO inference endpoints.

    Each predict call runs a full model forward pass (and video uploads are
    decoded first), so bursts must be capped well below the face endpoints."""
    rate = '30/minute'
    scope = 'monitoring'
