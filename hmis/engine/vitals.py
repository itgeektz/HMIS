"""Nursing vitals: normalisation, BMI, NEWS2 and configurable abnormal flags.

NEWS2 follows the Royal College of Physicians 2017 chart (SpO2 scale 1) and is
only computed for adults (age >= 16). Children are flagged against the
configurable age-banded reference ranges instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional

ADULT_AGE = 16

_num = re.compile(r"-?\d+(?:\.\d+)?")


def to_float(value) -> Optional[float]:
	"""Core *Vital Signs* stores temperature/pulse as Data, e.g. "37.2 C" or "88 bpm"."""
	if value is None or value == "":
		return None
	if isinstance(value, (int, float)):
		return float(value)
	m = _num.search(str(value))
	return float(m.group()) if m else None


def fahrenheit_to_celsius(f: float) -> float:
	return round((f - 32) * 5 / 9, 1)


def normalise_temperature(value) -> Optional[float]:
	t = to_float(value)
	if t is None:
		return None
	# anything above 45 is clearly Fahrenheit
	return fahrenheit_to_celsius(t) if t > 45 else t


def bmi(height, weight) -> Optional[float]:
	"""Height in metres (or centimetres, auto-detected) and weight in kg."""
	h, w = to_float(height), to_float(weight)
	if not h or not w:
		return None
	if h > 3:  # centimetres
		h = h / 100
	return round(w / (h * h), 1)


def bmi_category(value: Optional[float]) -> str:
	if value is None:
		return ""
	if value < 18.5:
		return "Underweight"
	if value < 25:
		return "Normal"
	if value < 30:
		return "Overweight"
	return "Obese"


# --------------------------------------------------------------------------- NEWS2


def _band(value, bands):
	for upper, score in bands:
		if value <= upper:
			return score
	return bands[-1][1]


def news2_components(
	respiratory_rate=None,
	spo2=None,
	on_oxygen: bool = False,
	systolic_bp=None,
	pulse=None,
	consciousness: str = "Alert",
	temperature=None,
) -> Dict[str, int]:
	c = {}
	rr = to_float(respiratory_rate)
	if rr is not None:
		c["respiratory_rate"] = _band(rr, [(8, 3), (11, 1), (20, 0), (24, 2), (float("inf"), 3)])
	s = to_float(spo2)
	if s is not None:
		c["spo2"] = _band(s, [(91, 3), (93, 2), (95, 1), (float("inf"), 0)])
	c["oxygen"] = 2 if on_oxygen else 0
	sbp = to_float(systolic_bp)
	if sbp is not None:
		c["systolic_bp"] = _band(sbp, [(90, 3), (100, 2), (110, 1), (219, 0), (float("inf"), 3)])
	p = to_float(pulse)
	if p is not None:
		c["pulse"] = _band(p, [(40, 3), (50, 1), (90, 0), (110, 1), (130, 2), (float("inf"), 3)])
	c["consciousness"] = 0 if (consciousness or "Alert").strip().lower() in ("alert", "a", "") else 3
	t = normalise_temperature(temperature)
	if t is not None:
		c["temperature"] = _band(t, [(35.0, 3), (36.0, 1), (38.0, 0), (39.0, 1), (float("inf"), 2)])
	return c


@dataclass
class News2:
	score: int
	risk: str  # Low | Low-Medium | Medium | High
	components: Dict[str, int]
	complete: bool
	response: str


def news2(age_years: Optional[float], **vitals) -> Optional[News2]:
	if age_years is not None and age_years < ADULT_AGE:
		return None
	comp = news2_components(**vitals)
	score = sum(comp.values())
	required = {"respiratory_rate", "spo2", "systolic_bp", "pulse", "temperature"}
	complete = required.issubset(comp)
	if score >= 7:
		risk, response = "High", "Emergency assessment by clinical team; consider critical care"
	elif score >= 5:
		risk, response = "Medium", "Urgent review by clinician within the hour"
	elif any(v == 3 for v in comp.values()):
		risk, response = "Low-Medium", "Urgent ward-based review of the red parameter"
	else:
		risk, response = "Low", "Continue routine monitoring"
	return News2(score, risk, comp, complete, response)


# --------------------------------------------------------------------------- reference ranges


@dataclass
class VitalRange:
	parameter: str
	min_age: float = 0
	max_age: float = 200
	low: Optional[float] = None
	high: Optional[float] = None
	critical_low: Optional[float] = None
	critical_high: Optional[float] = None


DEFAULT_ADULT_RANGES = [
	VitalRange("temperature", 16, 200, 36.1, 38.0, 35.0, 40.0),
	VitalRange("pulse", 16, 200, 51, 100, 40, 130),
	VitalRange("respiratory_rate", 16, 200, 12, 20, 8, 30),
	VitalRange("bp_systolic", 16, 200, 100, 139, 90, 180),
	VitalRange("bp_diastolic", 16, 200, 60, 89, 40, 120),
	VitalRange("spo2", 16, 200, 94, 100, 90, None),
	VitalRange("blood_glucose", 16, 200, 3.9, 7.8, 2.8, 20.0),
	VitalRange("pulse", 1, 16, 70, 120, 50, 160),
	VitalRange("respiratory_rate", 1, 16, 18, 30, 12, 45),
	VitalRange("pulse", 0, 1, 100, 160, 80, 200),
	VitalRange("respiratory_rate", 0, 1, 30, 50, 20, 70),
]


@dataclass
class VitalFlag:
	parameter: str
	value: float
	level: str  # Low | High | Critical Low | Critical High
	range_text: str = ""


def flag_vitals(values: Dict[str, object], age_years: float, ranges: List[VitalRange]) -> List[VitalFlag]:
	flags = []
	for param, raw in values.items():
		v = normalise_temperature(raw) if param == "temperature" else to_float(raw)
		if v is None:
			continue
		rng = next(
			(r for r in ranges if r.parameter == param and r.min_age <= (age_years or 0) < r.max_age), None
		)
		if not rng:
			continue
		text = f"{rng.low}-{rng.high}"
		if rng.critical_low is not None and v <= rng.critical_low:
			flags.append(VitalFlag(param, v, "Critical Low", text))
		elif rng.critical_high is not None and v >= rng.critical_high:
			flags.append(VitalFlag(param, v, "Critical High", text))
		elif rng.low is not None and v < rng.low:
			flags.append(VitalFlag(param, v, "Low", text))
		elif rng.high is not None and v > rng.high:
			flags.append(VitalFlag(param, v, "High", text))
	return flags


def has_critical(flags: List[VitalFlag]) -> bool:
	return any(f.level.startswith("Critical") for f in flags)
