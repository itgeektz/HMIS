"""Queue token engine.

Lifecycle (token is created *before* the patient is registered):

    Issued ──check-in (geo / QR / desk)──▶ Checked In ──register──▶ Registered
      │                                         │                       │
      └──expire──▶ Expired                      └──no-show──▶ No Show   ▼
                                                              Awaiting Vitals
                                                                     │
                                                         Ready for Consultation
                                                                     │
                                                             In Consultation
                                                                     │
                                                                 Completed

A token issued remotely (SMS/online/kiosk outside the building) only holds a
*provisional* time. Its real queue time is set ("converted") when the patient
proves physical presence, either by being inside the service point geofence or
by scanning the signed, daily-rotating QR code displayed at the location.
"""

from __future__ import annotations

import hashlib
import hmac
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, List, Optional

ISSUED = "Issued"
CHECKED_IN = "Checked In"
REGISTERED = "Registered"
AWAITING_VITALS = "Awaiting Vitals"
READY = "Ready for Consultation"
IN_CONSULTATION = "In Consultation"
COMPLETED = "Completed"
NO_SHOW = "No Show"
CANCELLED = "Cancelled"
EXPIRED = "Expired"

STATUSES = [
	ISSUED,
	CHECKED_IN,
	REGISTERED,
	AWAITING_VITALS,
	READY,
	IN_CONSULTATION,
	COMPLETED,
	NO_SHOW,
	CANCELLED,
	EXPIRED,
]

TRANSITIONS = {
	ISSUED: {CHECKED_IN, CANCELLED, EXPIRED},
	CHECKED_IN: {REGISTERED, NO_SHOW, CANCELLED},
	REGISTERED: {AWAITING_VITALS, READY, CANCELLED, NO_SHOW},
	AWAITING_VITALS: {READY, CANCELLED, NO_SHOW},
	READY: {IN_CONSULTATION, NO_SHOW, CANCELLED},
	IN_CONSULTATION: {COMPLETED, READY},
	COMPLETED: set(),
	NO_SHOW: {CHECKED_IN},  # patient came back; re-queue at the back
	CANCELLED: set(),
	EXPIRED: set(),
}

# statuses in which the patient is physically waiting and should be ordered
WAITING = (CHECKED_IN, REGISTERED, AWAITING_VITALS, READY)


class TokenError(ValueError):
	pass


def can_transition(current: str, new: str) -> bool:
	return new in TRANSITIONS.get(current, set())


def assert_transition(current: str, new: str) -> None:
	if not can_transition(current, new):
		raise TokenError(f"Token cannot move from '{current}' to '{new}'")


# --------------------------------------------------------------------------- numbering


def format_token_number(prefix: str, sequence: int, width: int = 3) -> str:
	"""``format_token_number("OPD", 7) -> "OPD-007"``."""
	if sequence < 1:
		raise TokenError("Token sequence must start at 1")
	prefix = (prefix or "T").strip().upper()
	return f"{prefix}-{str(sequence).zfill(width)}"


def next_sequence(last_sequence: Optional[int], last_date: Optional[date], today: date) -> int:
	"""Sequences reset daily per service point."""
	if not last_sequence or last_date != today:
		return 1
	return int(last_sequence) + 1


# --------------------------------------------------------------------------- geofence


EARTH_RADIUS_M = 6371008.8


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
	p1, p2 = math.radians(lat1), math.radians(lat2)
	dp = p2 - p1
	dl = math.radians(lon2 - lon1)
	a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
	return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


@dataclass
class GeoResult:
	inside: bool
	distance_m: float
	allowed_m: float
	reason: str = ""


def check_geofence(
	point_lat: float,
	point_lon: float,
	radius_m: float,
	lat: Optional[float],
	lon: Optional[float],
	accuracy_m: Optional[float] = None,
	max_accuracy_m: float = 100.0,
) -> GeoResult:
	"""A GPS fix counts if the reported position is within ``radius_m`` of the
	service point. Poor fixes (accuracy worse than ``max_accuracy_m``) are
	rejected rather than padded, so spoofing with a vague location fails."""
	if lat is None or lon is None:
		return GeoResult(False, float("inf"), radius_m, "No location supplied")
	if not (-90 <= lat <= 90 and -180 <= lon <= 180):
		return GeoResult(False, float("inf"), radius_m, "Invalid coordinates")
	if accuracy_m is not None and accuracy_m > max_accuracy_m:
		return GeoResult(
			False, float("inf"), radius_m, f"Location accuracy {accuracy_m:.0f} m is too low"
		)
	distance = haversine_m(point_lat, point_lon, lat, lon)
	tolerance = min(accuracy_m or 0.0, radius_m * 0.5)
	allowed = radius_m + tolerance
	inside = distance <= allowed
	return GeoResult(inside, round(distance, 1), allowed, "" if inside else "Outside service point area")


# --------------------------------------------------------------------------- QR


def _qr_message(service_point: str, day: date, window: int) -> bytes:
	return f"{service_point}|{day.isoformat()}|{window}".encode()


def qr_window(now: datetime, rotate_minutes: int) -> int:
	"""Index of the rotation window within the day (0 if rotation is daily)."""
	if not rotate_minutes or rotate_minutes >= 1440:
		return 0
	return (now.hour * 60 + now.minute) // rotate_minutes


def sign_qr(secret: str, service_point: str, now: datetime, rotate_minutes: int = 0) -> str:
	if not secret:
		raise TokenError("Service point has no QR secret")
	window = qr_window(now, rotate_minutes)
	sig = hmac.new(secret.encode(), _qr_message(service_point, now.date(), window), hashlib.sha256)
	return f"{service_point}.{now.date().isoformat()}.{window}.{sig.hexdigest()[:24]}"


def verify_qr(
	secret: str, payload: str, now: datetime, rotate_minutes: int = 0, grace_windows: int = 1
) -> Optional[str]:
	"""Return the service point name if the scanned payload is genuine and
	current, else ``None``. ``grace_windows`` tolerates a scan made just before
	rotation."""
	try:
		service_point, day_s, window_s, sig = payload.rsplit(".", 3)
		day = date.fromisoformat(day_s)
		window = int(window_s)
	except (ValueError, AttributeError):
		return None
	if day != now.date():
		return None
	current = qr_window(now, rotate_minutes)
	if not (current - grace_windows <= window <= current):
		return None
	expected = hmac.new(secret.encode(), _qr_message(service_point, day, window), hashlib.sha256)
	if not hmac.compare_digest(expected.hexdigest()[:24], sig):
		return None
	return service_point


# --------------------------------------------------------------------------- queue ordering


@dataclass
class QueueItem:
	name: str
	status: str
	checked_in_at: Optional[datetime]
	appointment_time: Optional[datetime] = None
	triage_level: int = 5  # 1 = immediate ... 5 = non-urgent (Manchester / ESI style)
	is_priority_group: bool = False  # elderly, pregnant, disabled — configurable
	sort_key: tuple = field(default=(), compare=False)


def queue_order(
	items: Iterable[QueueItem],
	now: datetime,
	appointment_grace_min: int = 15,
	priority_bonus_min: int = 10,
) -> List[QueueItem]:
	"""Fair ordering of waiting patients.

	1. Triage level (1 first). Emergency always jumps the queue.
	2. Effective arrival time, where
	   * appointment holders who arrive within the grace window are placed at
	     their appointment time (they keep the slot they booked),
	   * late appointment holders lose the slot and queue by arrival,
	   * priority groups get ``priority_bonus_min`` minutes credit.
	Tokens that never checked in are excluded: no physical presence, no place.
	"""
	result = []
	for it in items:
		if it.status not in WAITING or not it.checked_in_at:
			continue
		effective = it.checked_in_at
		if it.appointment_time:
			late_by = (it.checked_in_at - it.appointment_time).total_seconds() / 60
			if late_by <= appointment_grace_min:
				effective = min(it.checked_in_at, it.appointment_time)
		if it.is_priority_group:
			effective = effective - timedelta(minutes=priority_bonus_min)
		it.sort_key = (int(it.triage_level or 5), effective, it.name)
		result.append(it)
	result.sort(key=lambda x: x.sort_key)
	return result


def estimate_wait_minutes(position: int, avg_service_min: float, active_counters: int) -> int:
	"""Position is 1-based. Zero people ahead -> 0 minutes."""
	counters = max(int(active_counters or 1), 1)
	ahead = max(position - 1, 0)
	return int(math.ceil(ahead * float(avg_service_min or 0) / counters))


def provisional_time(issued_at: datetime, people_ahead: int, avg_service_min: float, counters: int) -> datetime:
	"""Indicative time given to a remotely issued token. It is replaced by the
	real queue position at check-in."""
	return issued_at + timedelta(minutes=estimate_wait_minutes(people_ahead + 1, avg_service_min, counters))


def is_expired(issued_at: datetime, now: datetime, validity_minutes: int) -> bool:
	return bool(validity_minutes) and now > issued_at + timedelta(minutes=validity_minutes)
