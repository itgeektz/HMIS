"""Fallbacks when DHA/HIE is slow or down.

* Circuit breaker: after N consecutive failures the circuit opens; calls are
  queued instead of attempted until a cool-down passes, then one probe
  (half-open) decides whether to close it again.
* Outbox retries with exponential backoff and jitter, ordered by deadline so
  the SHR 24-hour rule and claim deadlines are protected first.
* Degraded modes: what each workflow does while DHA is unavailable. Emergency
  care is never blocked.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

CLOSED, OPEN, HALF_OPEN = "closed", "open", "half_open"


@dataclass
class Breaker:
	state: str = CLOSED
	failures: int = 0
	opened_at: Optional[datetime] = None
	threshold: int = 5
	cooldown_seconds: int = 120

	def allow(self, now: datetime) -> bool:
		if self.state == OPEN:
			if self.opened_at and (now - self.opened_at).total_seconds() >= self.cooldown_seconds:
				self.state = HALF_OPEN
				return True
			return False
		return True

	def record(self, ok: bool, now: datetime) -> None:
		if ok:
			self.state, self.failures, self.opened_at = CLOSED, 0, None
			return
		self.failures += 1
		if self.state == HALF_OPEN or self.failures >= self.threshold:
			self.state, self.opened_at = OPEN, now


RETRYABLE_STATUS = {408, 425, 429, 500, 502, 503, 504}


def retryable(status: Optional[int], network_error: bool = False) -> bool:
	return network_error or (status in RETRYABLE_STATUS)


def next_attempt(attempts: int, now: datetime, base_seconds: int = 30, cap_seconds: int = 3600, jitter: float = 0.2,
	rng: random.Random = None) -> datetime:
	rng = rng or random.Random()
	delay = min(cap_seconds, base_seconds * (2 ** max(attempts - 1, 0)))
	delay = delay * (1 + rng.uniform(-jitter, jitter))
	return now + timedelta(seconds=delay)


def priority(deadline: Optional[datetime], now: datetime, kind: str) -> tuple:
	"""Lower sorts first: overdue/near deadlines, then emergency claims, then SHR, then the rest."""
	rank = {"emergency_claim": 0, "claim": 1, "shr_bundle": 2, "shr_close": 3}.get(kind, 5)
	secs = (deadline - now).total_seconds() if deadline else 10**9
	return (secs, rank)


DEGRADED = {
	"client_verification": "Register locally, flag 'CR unverified', reconcile from the worklist when DHA is back",
	"eligibility": "Treat; mark eligibility pending; do not block clinical care; re-check before billing",
	"claim_consent": "Queue OTP request; record manual consent evidence for reconciliation; no claim lines until consent succeeds",
	"preauth": "Save as draft; submit automatically when DHA is back; patient informed of pending status",
	"claim_submit": "Queue with deadline priority; alert billing when within 24h of the deadline",
	"shr_bundle": "Queue; the 7-day offline window (reg. 19(6)) applies; never drop",
	"emergency": "Never blocked: open the ECCIF claim later with the presentation time",
	"practitioner_check": "Use the last successful registry result (cached) for up to 24h, then block preauths",
}
