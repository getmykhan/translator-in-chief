"""Per-client rate limiting. Callers pass the time in (seconds) so tests control the clock."""


class ClockError(Exception):
    pass


class TokenBucket:
    def __init__(self, capacity: float, refill_per_sec: float):
        if capacity <= 0 or refill_per_sec < 0:
            raise ValueError("capacity must be positive and refill non-negative")
        self.capacity = capacity
        self.refill_per_sec = refill_per_sec
        self._tokens = capacity
        self._last = None

    def _refill(self, now: float) -> None:
        if self._last is not None:
            if now < self._last:
                raise ClockError("clock went backwards")
            self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.refill_per_sec)
        self._last = now

    def try_take(self, now: float, cost: float) -> bool:
        if cost <= 0:
            raise ValueError("cost must be positive")
        self._refill(now)
        if cost <= self._tokens:
            self._tokens -= cost
            return True
        return False

    def available(self, now: float) -> float:
        self._refill(now)
        return round(self._tokens, 6)

    def wait_time(self, now: float, cost: float) -> float:
        """Seconds until `cost` tokens will be available (0 if they are now)."""
        self._refill(now)
        if cost > self.capacity:
            return float("inf")
        missing = cost - self._tokens
        if missing <= 0:
            return 0.0
        if self.refill_per_sec == 0:
            return float("inf")
        return missing / self.refill_per_sec
