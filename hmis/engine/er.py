"""Emergency department rules, free of Frappe so they can be unit-tested.

Triage (SATS with TEWS, ESI, Manchester), time targets, observation charging, case status and
disposition rules.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import ceil
from typing import Dict, List, Optional, Sequence, Tuple


class ERRuleError(Exception):
	"""An ER rule refused the action; the message is shown to the user."""


# --------------------------------------------------------------------------- triage scales


@dataclass
class Level:
	name: str  # e.g. "Red"
	rank: int  # 1 = most urgent
	colour: str
	target_minutes: int  # door (or triage) to doctor


SCALES: Dict[str, List[Level]] = {
	# South African Triage Scale (adult), used widely in Kenya and Tanzania
	"SATS": [Level("Red", 1, "#d32f2f", 0), Level("Orange", 2, "#f57c00", 10), Level("Yellow", 3, "#fbc02d", 60), Level("Green", 4, "#388e3c", 240),
		Level("Blue", 5, "#1565c0", 0)],
	"ESI": [Level("ESI 1", 1, "#d32f2f", 0), Level("ESI 2", 2, "#f57c00", 10), Level("ESI 3", 3, "#fbc02d", 30), Level("ESI 4", 4, "#388e3c", 60),
		Level("ESI 5", 5, "#1565c0", 120)],
	"Manchester": [Level("Red", 1, "#d32f2f", 0), Level("Orange", 2, "#f57c00", 10), Level("Yellow", 3, "#fbc02d", 60), Level("Green", 4, "#388e3c", 120),
		Level("Blue", 5, "#1565c0", 240)],
}


@dataclass
class Vitals:
	mobility: Optional[str] = None  # Walking | With help | Stretcher/immobile
	rr: Optional[float] = None
	hr: Optional[float] = None
	sbp: Optional[float] = None
	temp: Optional[float] = None
	avpu: Optional[str] = None  # Alert | Voice | Pain | Unresponsive
	trauma: bool = False


def _band(value, bands):
	for upper, score in bands:
		if value < upper:
			return score
	return bands[-1][1]


def tews(v: Vitals) -> Tuple[int, List[str]]:
	"""SATS Triage Early Warning Score (adult). Returns (score, missing items)."""
	missing, score = [], 0
	if v.mobility is None:
		missing.append("mobility")
	else:
		score += {"Walking": 0, "With help": 1, "Stretcher/immobile": 2}[v.mobility]
	if v.rr is None:
		missing.append("respiratory rate")
	else:
		score += _band(v.rr, [(9, 3), (15, 0), (21, 1), (30, 2), (10**6, 3)])
	if v.hr is None:
		missing.append("heart rate")
	else:
		score += _band(v.hr, [(41, 3), (51, 1), (101, 0), (111, 1), (130, 2), (10**6, 3)])
	if v.sbp is None:
		missing.append("systolic BP")
	else:
		score += _band(v.sbp, [(71, 3), (81, 2), (101, 1), (200, 0), (10**6, 2)])
	if v.temp is None:
		missing.append("temperature")
	else:
		score += 2 if v.temp < 35 or v.temp > 38.4 else 0
	if v.avpu is None:
		missing.append("AVPU")
	else:
		score += {"Alert": 0, "Voice": 1, "Pain": 2, "Unresponsive": 3}[v.avpu]
	score += 1 if v.trauma else 0
	return score, missing


def sats_level(score: int, discriminator: Optional[str] = None) -> str:
	"""Level from TEWS; an emergency or very-urgent sign upgrades it (never downgrades)."""
	by_score = "Red" if score >= 7 else "Orange" if score >= 5 else "Yellow" if score >= 3 else "Green"
	order = ["Red", "Orange", "Yellow", "Green"]
	if discriminator in order and order.index(discriminator) < order.index(by_score):
		return discriminator
	return by_score


def level(scale: str, name: str) -> Level:
	for lv in SCALES.get(scale, []):
		if lv.name == name:
			return lv
	raise ERRuleError(f"{name} is not a level of {scale}")


def triage(scale: str, vitals: Optional[Vitals] = None, chosen: Optional[str] = None, discriminator: Optional[str] = None,
	override_reason: Optional[str] = None) -> Tuple[Level, Optional[int]]:
	"""(level, TEWS or None). SATS computes from vitals; a nurse may choose another level with a reason."""
	score = None
	if scale == "SATS" and vitals is not None:
		score, missing = tews(vitals)
		if missing and not chosen:
			raise ERRuleError("Enter " + ", ".join(missing) + " to compute TEWS, or choose a level with a reason")
		computed = sats_level(score, discriminator) if not missing else None
		if chosen and chosen != computed:
			if not (override_reason or "").strip():
				raise ERRuleError(f"TEWS gives {computed or 'no level (incomplete)'}; give a reason to triage as {chosen}")
			return level(scale, chosen), score
		return level(scale, computed), score
	if not chosen:
		raise ERRuleError("Choose a triage level")
	return level(scale, chosen), score


# --------------------------------------------------------------------------- time targets


def minutes_between(a: Optional[datetime], b: Optional[datetime]) -> Optional[float]:
	if not a or not b:
		return None
	return round((b - a).total_seconds() / 60, 1)


def overdue(arrived: datetime, triaged: Optional[datetime], seen: Optional[datetime], now: datetime, door_to_triage: int,
	lv: Optional[Level]) -> List[str]:
	"""Targets missed so far: door-to-triage, then triage-to-doctor by level."""
	out = []
	if not triaged and door_to_triage and (now - arrived).total_seconds() > door_to_triage * 60:
		out.append(f"not triaged within {door_to_triage} min")
	if triaged and not seen and lv is not None and lv.name not in ("Blue",):
		if (now - triaged).total_seconds() > lv.target_minutes * 60:
			out.append(f"not seen by a doctor within {lv.target_minutes} min ({lv.name})")
	return out


# --------------------------------------------------------------------------- observation


def observation_blocks(start: datetime, end: datetime, block_hours: float) -> int:
	"""Flat fee per block started (default 6 h); at least one block."""
	if end <= start:
		return 1
	return max(1, ceil((end - start).total_seconds() / 3600 / (block_hours or 6)))


def observation_exceeded(start: datetime, now: datetime, max_hours: float) -> bool:
	return bool(max_hours) and (now - start).total_seconds() > max_hours * 3600


# --------------------------------------------------------------------------- case status

FLOW = {
	"Waiting Triage": ("Triaged", "Under Treatment", "Absconded", "Died", "Cancelled"),
	"Triaged": ("Under Treatment", "Observation", "Absconded", "Died", "Discharged", "Referred", "LAMA", "Admitted"),
	"Under Treatment": ("Observation", "Discharged", "Admitted", "Referred", "LAMA", "Absconded", "Died"),
	"Observation": ("Under Treatment", "Discharged", "Admitted", "Referred", "LAMA", "Absconded", "Died"),
}
DISPOSITIONS = ("Discharged", "Admitted", "Referred", "LAMA", "Absconded", "Died")
OPEN = tuple(FLOW)


def move(current: str, new: str) -> str:
	if new not in FLOW.get(current, ()):
		raise ERRuleError(f"An ER case that is {current} cannot become {new}")
	return new


def check_disposition(disposition: str, *, death_time=None, cause=None, referral_to=None, lama_signed=False, has_doctor=False) -> None:
	if disposition not in DISPOSITIONS:
		raise ERRuleError(f"Unknown disposition {disposition}")
	if disposition in ("Discharged", "Admitted", "Referred") and not has_doctor:
		raise ERRuleError("A doctor must see the patient before discharge, admission or referral")
	if disposition == "Died" and not (death_time and (cause or "").strip()):
		raise ERRuleError("Record the time and cause of death")
	if disposition == "Referred" and not (referral_to or "").strip():
		raise ERRuleError("Name the facility the patient is referred to")
	if disposition == "LAMA" and not lama_signed:
		raise ERRuleError("Leaving against medical advice needs the signed discharge-against-advice form")


# --------------------------------------------------------------------------- mass casualty


def mci_ids(batch: str, count: int, start: int = 1) -> List[str]:
	if count < 1 or count > 500:
		raise ERRuleError("Register 1 to 500 casualties at a time")
	return [f"{batch}-{i:03d}" for i in range(start, start + count)]


# --------------------------------------------------------------------------- reports


@dataclass
class CaseTimes:
	arrived: datetime
	triaged: Optional[datetime]
	seen: Optional[datetime]
	left: Optional[datetime]
	level: Optional[str]
	disposition: Optional[str]


def kpis(cases: Sequence[CaseTimes]) -> Dict[str, object]:
	def median(xs):
		xs = sorted(x for x in xs if x is not None)
		if not xs:
			return None
		m = len(xs) // 2
		return xs[m] if len(xs) % 2 else round((xs[m - 1] + xs[m]) / 2, 1)

	disp: Dict[str, int] = {}
	for c in cases:
		if c.disposition:
			disp[c.disposition] = disp.get(c.disposition, 0) + 1
	return {
		"cases": len(cases),
		"median_door_to_triage_min": median([minutes_between(c.arrived, c.triaged) for c in cases]),
		"median_door_to_doctor_min": median([minutes_between(c.arrived, c.seen) for c in cases]),
		"median_length_of_stay_min": median([minutes_between(c.arrived, c.left) for c in cases]),
		"left_without_being_seen": sum(1 for c in cases if c.disposition in ("Absconded", "LAMA") and not c.seen),
		"dispositions": disp,
	}
