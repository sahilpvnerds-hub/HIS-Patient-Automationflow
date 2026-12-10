"""Throttle classes that read the clock at call time.

DRF's throttles capture ``time.time`` as a class attribute; resolving it per call keeps
them working with clock-mocking tools and has no runtime cost.
"""

import time

from rest_framework.throttling import AnonRateThrottle, ScopedRateThrottle, UserRateThrottle


class _ClockMixin:
    def timer(self) -> float:
        return time.time()


class AnonThrottle(_ClockMixin, AnonRateThrottle):
    pass


class UserThrottle(_ClockMixin, UserRateThrottle):
    pass


class LoginThrottle(_ClockMixin, ScopedRateThrottle):
    """Brute-force protection for the login endpoint (scope ``login``)."""
