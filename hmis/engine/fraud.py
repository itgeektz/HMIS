"""Fraud, waste and abuse signals (hospital-side), scored per claim.

Each signal is a cheap, explainable rule over facts the adapter gathers.
The score routes a claim to a reviewer (maker-checker) before submission; it
never auto-rejects, because a false positive must not delay care or payment
without a human decision.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence


@dataclass
class ClaimFacts:
	claim_value: float
	clinician_peer_values: Sequence[float] = ()  # recent claim values of peers in same department
	patient_visits_window: int = 0  # visits by the patient at this facility in the window
	billed_after_death: bool = False
	lines_without_evidence: int = 0  # lab without result, drug not dispensed, procedure without note
	unbundled_lines: int = 0
	icu_days_billed: int = 0
	icu_days_in_bed: int = 0  # from bed movement records
	consent_overrides_by_user: int = 0  # manual/override consents by the submitting user in window
	backdated_hours: float = 0  # max gap between service time and record creation
	emergency_without_triage: bool = False  # ECCIF claim with no high-acuity triage / stabilisation time
	after_hours_high_value: bool = False
	tariff_breach_attempts: int = 0
	duplicate_suspect: bool = False


@dataclass
class Signal:
	code: str
	weight: int
	message: str


@dataclass
class RiskResult:
	score: int
	level: str  # Low | Medium | High
	signals: List[Signal] = field(default_factory=list)

	@property
	def needs_review(self) -> bool:
		return self.level != "Low"


DEFAULT_WEIGHTS = {
	"BILLED_AFTER_DEATH": 60,
	"NO_EVIDENCE": 25,
	"UNBUNDLING": 25,
	"ICU_MISMATCH": 35,
	"CLINICIAN_OUTLIER": 20,
	"FREQUENT_PATIENT": 15,
	"CONSENT_OVERRIDES": 20,
	"BACKDATED": 15,
	"ECCIF_MISCLASSIFIED": 30,
	"AFTER_HOURS_HIGH_VALUE": 10,
	"TARIFF_BREACH": 10,
	"DUPLICATE": 40,
}


def zscore(value: float, population: Sequence[float]) -> Optional[float]:
	pop = [float(x) for x in population if x is not None]
	if len(pop) < 5:
		return None
	sd = statistics.pstdev(pop)
	if sd == 0:
		return None
	return (float(value) - statistics.mean(pop)) / sd


def assess(f: ClaimFacts, weights: Dict[str, int] = None, frequent_visits: int = 4, outlier_z: float = 3.0,
	backdate_hours: float = 48, override_limit: int = 5, medium: int = 25, high: int = 50) -> RiskResult:
	w = dict(DEFAULT_WEIGHTS, **(weights or {}))
	s: List[Signal] = []
	if f.billed_after_death:
		s.append(Signal("BILLED_AFTER_DEATH", w["BILLED_AFTER_DEATH"], "Services dated after the recorded death"))
	if f.duplicate_suspect:
		s.append(Signal("DUPLICATE", w["DUPLICATE"], "Possible duplicate of another claim"))
	if f.lines_without_evidence:
		s.append(Signal("NO_EVIDENCE", w["NO_EVIDENCE"], f"{f.lines_without_evidence} billed line(s) without clinical evidence (result, dispense or note)"))
	if f.unbundled_lines:
		s.append(Signal("UNBUNDLING", w["UNBUNDLING"], f"{f.unbundled_lines} line(s) already paid inside a package or case rate"))
	if f.icu_days_billed > f.icu_days_in_bed:
		s.append(Signal("ICU_MISMATCH", w["ICU_MISMATCH"], f"ICU days billed ({f.icu_days_billed}) exceed days in an ICU bed ({f.icu_days_in_bed})"))
	z = zscore(f.claim_value, f.clinician_peer_values)
	if z is not None and z >= outlier_z:
		s.append(Signal("CLINICIAN_OUTLIER", w["CLINICIAN_OUTLIER"], f"Claim value is {z:.1f} SD above department peers"))
	if f.patient_visits_window >= frequent_visits:
		s.append(Signal("FREQUENT_PATIENT", w["FREQUENT_PATIENT"], f"Patient has {f.patient_visits_window} visits in the review window"))
	if f.consent_overrides_by_user >= override_limit:
		s.append(Signal("CONSENT_OVERRIDES", w["CONSENT_OVERRIDES"], f"Submitting user recorded {f.consent_overrides_by_user} consent overrides recently"))
	if f.backdated_hours >= backdate_hours:
		s.append(Signal("BACKDATED", w["BACKDATED"], f"Entries recorded {f.backdated_hours:.0f}h after the service time"))
	if f.emergency_without_triage:
		s.append(Signal("ECCIF_MISCLASSIFIED", w["ECCIF_MISCLASSIFIED"], "Emergency (ECCIF) claim without emergency triage or stabilisation time"))
	if f.after_hours_high_value:
		s.append(Signal("AFTER_HOURS_HIGH_VALUE", w["AFTER_HOURS_HIGH_VALUE"], "High-value services recorded out of hours"))
	if f.tariff_breach_attempts:
		s.append(Signal("TARIFF_BREACH", w["TARIFF_BREACH"], f"{f.tariff_breach_attempts} line(s) priced above tariff"))
	raw = sum(x.weight for x in s)
	score = int(min(100, round(100 * (1 - math.exp(-raw / 60))))) if raw else 0
	level = "High" if score >= high else "Medium" if score >= medium else "Low"
	return RiskResult(score, level, sorted(s, key=lambda x: -x.weight))
