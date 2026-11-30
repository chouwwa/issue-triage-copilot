"""Process-local sliding-window quota accounting."""

from collections import deque
from time import monotonic


class RateBudget:
    def __init__(self, rpm, tpm=None, clock=monotonic, window_s=60.0):
        if rpm < 1 or (tpm is not None and tpm < 1) or window_s <= 0:
            raise ValueError("Quota limits and window must be positive")
        self.rpm = rpm
        self.tpm = tpm
        self.clock = clock
        self.window_s = window_s
        self._entries = deque()
        self._tokens = 0

    def _prune(self, now):
        while self._entries and self._entries[0][0] <= now - self.window_s:
            _, tokens = self._entries.popleft()
            self._tokens -= tokens

    def can_spend(self, est_tokens=0):
        self._prune(self.clock())
        return (len(self._entries) < self.rpm
                and (self.tpm is None or self._tokens + est_tokens <= self.tpm))

    def record(self, tokens):
        now = self.clock()
        self._prune(now)
        self._entries.append((now, tokens))
        self._tokens += tokens

    def seconds_until_available(self):
        now = self.clock()
        self._prune(now)
        if self.can_spend(1):
            return 0.0
        remaining = self._tokens
        requests = len(self._entries)
        for timestamp, tokens in self._entries:
            remaining -= tokens
            requests -= 1
            if requests < self.rpm and (self.tpm is None or remaining < self.tpm):
                return max(0.0, timestamp + self.window_s - now)
        return 0.0

    @property
    def requests_in_window(self):
        self._prune(self.clock())
        return len(self._entries)

    @property
    def tokens_in_window(self):
        self._prune(self.clock())
        return self._tokens
