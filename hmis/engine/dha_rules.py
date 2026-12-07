"""Kenya DHA / SHA business rules (Digital Health Act 2023, SHI Act 2023,
Data Exchange Component Regulations 2025, DHA HIE eClaims documentation).

Pure python. Every rule here is something the HIE either rejects or SHA's
contract penalises, so the HMIS checks it *before* calling DHA. Values that
DHA may change (day thresholds, deadlines) are parameters with the published
defaults, so sites can adjust them from DHA Settings without code changes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Set

# --------------------------------------------------------------------------- interventions

PER_DIEM, CASE, ADDON, FEE, CAPITATION = "per_diem", "case", "addon", "fee", "capitation"

OP, IP = "OUTPATIENT", "INPATIENT"


@dataclass
class Intervention:
	code: str
	name: str = ""
	access_point: str = "OP and IP"  # OP | IP | OP and IP | MR
	levels: Set[int] = field(default_factory=set)  # empty = any
	schemes: Set[str] = field(default_factory=set)  # UHC (SHIF) | PMF (POMSF) | ECCIF; empty = any
	payment: str = "Fee for service"  # Fee for service | Capitation | Per diem | Case based | Fixed fee
	kind: str = FEE  # per_diem | case | addon | fee | capitation
	tariff: float = 0.0
	needs_preauth: bool = False
	needs_manual_preauth_approval: bool = False  # elective: approved before the visit
	requires_surgical_preauth: bool = False
	needs_doctor_authorization: bool = False
	required_doc_types: Set[str] = field(default_factory=set)
	diagnosis_prefixes: List[str] = field(default_factory=list)  # ICD-11 accepted for this code
	min_age: Optional[float] = None
	max_age: Optional[float] = None
	gender: Optional[str] = None
	global_nights: int = 0  # nights covered after a surgery / delivery case rate
	critical_care: bool = False
	emergency: bool = False
	package_items: Set[str] = field(default_factory=set)  # local items bundled inside the tariff


class RuleStop(ValueError):
	"""A move SHA does not allow; the UI must block it, not work around it."""


def _allows_setting(iv: Intervention, service_type: str) -> bool:
	ap = (iv.access_point or "").upper().replace(" ", "")
	if ap in ("OPANDIP", "IPANDOP", "BOTH", ""):
		return True
	if ap == "MR":
		return True
	return (ap == "OP" and service_type == OP) or (ap == "IP" and service_type == IP)


@dataclass
class Finding:
	code: str
	severity: str  # block | warn | info
	message: str
	amount_at_risk: float = 0.0


def check_intervention_fit(
	iv: Intervention,
	service_type: str,
	facility_level: Optional[int] = None,
	scheme: Optional[str] = None,
	age: Optional[float] = None,
	gender: Optional[str] = None,
	diagnoses: Sequence[str] = (),
) -> List[Finding]:
	out = []
	if not _allows_setting(iv, service_type):
		out.append(Finding("ACCESS_POINT", "block", f"{iv.code} is {iv.access_point} only; visit is {service_type.lower()}"))
	if iv.levels and facility_level and facility_level not in iv.levels:
		out.append(Finding("FACILITY_LEVEL", "block", f"{iv.code} applies to levels {sorted(iv.levels)}; facility is level {facility_level}"))
	if iv.schemes and scheme and scheme not in iv.schemes:
		out.append(Finding("SCHEME", "block", f"{iv.code} is for {', '.join(sorted(iv.schemes))}, not {scheme}"))
	if iv.min_age is not None and age is not None and age < iv.min_age:
		out.append(Finding("AGE", "block", f"{iv.code} needs age >= {iv.min_age:g}"))
	if iv.max_age is not None and age is not None and age > iv.max_age:
		out.append(Finding("AGE", "block", f"{iv.code} needs age <= {iv.max_age:g}"))
	if iv.gender and gender and iv.gender.lower()[0] != gender.lower()[0]:
		out.append(Finding("GENDER", "block", f"{iv.code} is for {iv.gender} patients"))
	if iv.diagnosis_prefixes:
		ok = any(str(d).upper().startswith(p.upper()) for d in diagnoses for p in iv.diagnosis_prefixes)
		if not ok:
			out.append(Finding("DIAGNOSIS_LIST", "block", f"No diagnosis from {iv.code}'s accepted ICD-11 list ({', '.join(iv.diagnosis_prefixes[:8])}…)"))
	if iv.payment.lower().startswith("capitation"):
		out.append(Finding("CAPITATION", "info", f"{iv.code} is capitation: record the visit; no per-visit payment"))
	return out


# --------------------------------------------------------------------------- preauth routing

ROUTE_EMERGENCY = "EMERGENCY"  # ECCIF: /claims/emergency, doctor approves by OTP, no preauth
ROUTE_ELECTIVE = "ELECTIVE_PREVISIT"  # /claims/authorize -> /preauths before the visit
ROUTE_NORMAL = "NORMAL_PREAUTH"  # /claims/visit then /preauths, poll to FINALISED
ROUTE_NONE = "NO_PREAUTH"


@dataclass
class Route:
	route: str
	surgical_form: bool = False
	doctor_consent: bool = False
	required_docs: Set[str] = field(default_factory=set)
	note: str = ""


def preauth_route(iv: Intervention, emergency: bool = False, admitted_now: bool = False, service_type: str = OP) -> Route:
	"""Decide the screen from SHA's flags, never from the access point alone."""
	if emergency or iv.emergency:
		return Route(ROUTE_EMERGENCY, note="ECCIF emergency: treat first, eligibility is not a condition")
	if iv.needs_preauth and iv.needs_manual_preauth_approval:
		if admitted_now:
			raise RuleStop(
				f"{iv.code} needs elective (pre-visit) approval; it cannot be added to an open admission. "
				"Use the emergency/normal route if the case is urgent, or plan it as a new elective admission."
			)
		return Route(ROUTE_ELECTIVE, iv.requires_surgical_preauth, iv.needs_doctor_authorization, set(iv.required_doc_types),
			f"Pre-visit authorisation with service_type {service_type}; admit within the approval validity")
	if iv.needs_preauth:
		return Route(ROUTE_NORMAL, iv.requires_surgical_preauth, iv.needs_doctor_authorization, set(iv.required_doc_types))
	return Route(ROUTE_NONE, doctor_consent=iv.needs_doctor_authorization)


# --------------------------------------------------------------------------- switch vs add


@dataclass
class ActiveIntervention:
	code: str
	kind: str
	started: datetime
	global_until: Optional[datetime] = None  # end of surgery/delivery covered nights


@dataclass
class ChangeDecision:
	action: str  # SWITCH | ADD | STOP
	replaces: Optional[str] = None
	reason: str = ""


def decide_change(
	active: Sequence[ActiveIntervention],
	new: Intervention,
	now: datetime,
	allowed_pairs: Set[frozenset] = frozenset(),
	blocked_in_admission: Set[str] = frozenset(),
	elective_admitted: bool = True,
) -> ChangeDecision:
	"""Switch replaces the single active per-diem; Add attaches a case/add-on code
	the combination rules allow. Anything else is a real SHIF stop."""
	if new.code in blocked_in_admission:
		return ChangeDecision("STOP", reason=f"{new.code} is not allowed during an admission (pending DHA ruling)")
	if new.needs_preauth and new.needs_manual_preauth_approval and elective_admitted:
		return ChangeDecision("STOP", reason="Planned (manual-preauth) services cannot be added to an open stay")
	in_global = [a for a in active if a.global_until and now < a.global_until]
	if new.kind == PER_DIEM:
		if in_global:
			return ChangeDecision("STOP", reason=f"No daily rate inside the period covered by {in_global[0].code} (until {in_global[0].global_until:%Y-%m-%d %H:%M})")
		current = [a for a in active if a.kind == PER_DIEM]
		if current:
			return ChangeDecision("SWITCH", replaces=current[0].code, reason="One active per-diem per claim: switch")
		return ChangeDecision("ADD", reason="First per-diem on the claim")
	# case rate / add-on
	for a in active:
		if a.code == new.code:
			return ChangeDecision("STOP", reason=f"{new.code} is already on the claim")
		if allowed_pairs and frozenset({_prefix(a.code), _prefix(new.code)}) not in allowed_pairs and frozenset({a.code, new.code}) not in allowed_pairs:
			return ChangeDecision("STOP", reason=f"{a.code} and {new.code} are not an allowed combination")
	return ChangeDecision("ADD", reason="Allowed combination")


def _prefix(code: str) -> str:
	"""SHA-07-001 -> SHA-07 (benefit-level combination rules)."""
	parts = (code or "").split("-")
	return "-".join(parts[:2]) if len(parts) >= 2 else code


def delivery_window_end(delivered_at: datetime, caesarean: bool, normal_hours: int = 48, cs_hours: int = 72) -> datetime:
	return delivered_at + timedelta(hours=cs_hours if caesarean else normal_hours)


# --------------------------------------------------------------------------- critical care


@dataclass
class CriticalCareStatus:
	days: int
	state: str  # OK | WARN_PREAUTH | PREAUTH_REQUIRED | OVER_MAX | SWITCH_TO_WARD
	message: str


def critical_care_status(days: int, preauth_in_place: bool, scheme: str = "UHC", warn_day: int = 10,
	preauth_from_day: int = 13, max_days: int = 30, pomsf_switch_day: int = 12) -> CriticalCareStatus:
	if scheme == "PMF" and days >= pomsf_switch_day and not preauth_in_place:
		return CriticalCareStatus(days, "SWITCH_TO_WARD", f"POMSF: switch to the inpatient code at day {pomsf_switch_day} unless a preauth is in place")
	if days > max_days:
		return CriticalCareStatus(days, "OVER_MAX", f"Beyond day {max_days}: move to the standard code")
	if days >= preauth_from_day and not preauth_in_place:
		return CriticalCareStatus(days, "PREAUTH_REQUIRED", f"Day {days}: preauth required from day {preauth_from_day}")
	if days >= warn_day and not preauth_in_place:
		return CriticalCareStatus(days, "WARN_PREAUTH", f"Day {days}: prepare the critical-care preauth before day {preauth_from_day}")
	return CriticalCareStatus(days, "OK", f"Day {days} of critical care")


# --------------------------------------------------------------------------- deadlines


@dataclass
class Deadlines:
	claim_submission_days: int = 7  # after discharge / visit end
	emergency_submission_hours: int = 24  # from presentation
	partial_to_full_days: int = 7
	preauth_validity_days: int = 7  # approved elective preauth must be used
	shr_hours: int = 24  # reg. 19(5)
	shr_offline_days: int = 7  # reg. 19(6)


def claim_deadline(visit_end: datetime, emergency_presented: Optional[datetime] = None, d: Deadlines = Deadlines()) -> datetime:
	if emergency_presented:
		return emergency_presented + timedelta(hours=d.emergency_submission_hours)
	return visit_end + timedelta(days=d.claim_submission_days)


def shr_deadline(encounter_end: datetime, offline: bool = False, d: Deadlines = Deadlines()) -> datetime:
	return encounter_end + (timedelta(days=d.shr_offline_days) if offline else timedelta(hours=d.shr_hours))


def time_left(deadline: datetime, now: datetime) -> str:
	secs = (deadline - now).total_seconds()
	if secs <= 0:
		return "overdue"
	h = int(secs // 3600)
	return f"{h // 24}d {h % 24}h" if h >= 24 else f"{h}h {int(secs % 3600 // 60)}m"


# --------------------------------------------------------------------------- resubmission & discharge


@dataclass
class ClaimLineSnapshot:
	key: str  # intervention/item code + service date
	amount: float


def resubmission_violations(original: Iterable[ClaimLineSnapshot], new: Iterable[ClaimLineSnapshot],
	original_dx: Iterable[str], new_dx: Iterable[str]) -> List[Finding]:
	"""A sent-back claim may gain documents and diagnoses, or lower amounts. Nothing else."""
	orig = {x.key: x.amount for x in original}
	out = []
	for ln in new:
		if ln.key not in orig:
			out.append(Finding("RESUB_NEW_LINE", "block", f"New line {ln.key} cannot be added on resubmission; bill it to the next payer"))
		elif ln.amount > orig[ln.key] + 0.005:
			out.append(Finding("RESUB_AMOUNT_UP", "block", f"{ln.key}: amount can only be lowered ({orig[ln.key]:g} -> {ln.amount:g})"))
	missing = set(original_dx) - set(new_dx)
	if missing:
		out.append(Finding("RESUB_DX_REMOVED", "warn", f"Diagnoses removed on resubmission: {', '.join(sorted(missing))}"))
	return out


def discharge_findings(admitted: datetime, discharged: datetime, reason: str, attachments: Set[str],
	doctor_attached: bool, previewed: bool, per_diem: bool, partial: bool = False) -> List[Finding]:
	out = []
	if discharged < admitted:
		out.append(Finding("DISCHARGE_BEFORE_ADMISSION", "block", "Discharge date is before admission"))
	elif per_diem and discharged.date() == admitted.date():
		out.append(Finding("SAME_DAY_PER_DIEM", "warn", "Admission and discharge on the same day: no per diem is paid"))
	if not doctor_attached:
		out.append(Finding("NO_CLAIM_DOCTOR", "block", "Attach the claim doctor before discharge"))
	if not previewed:
		out.append(Finding("NO_PREVIEW", "block", "Run claim preview before discharge"))
	if (reason or "").upper() == "DECEASED" and not partial and "DEATH_NOTICE" not in attachments:
		out.append(Finding("DEATH_DOCS", "block", "Deceased: attach DEATH_NOTICE before full discharge (use PARTIAL to release the body)"))
	return out


def deceased_block(is_alive: bool, action: str) -> Optional[Finding]:
	if not is_alive and action in ("NEW_VISIT", "NEW_CLAIM", "NEW_PREAUTH"):
		return Finding("DECEASED", "block", "Registry shows the patient as deceased: only the current admission can be completed")
	return None


def emergency_charge_findings(emergency: bool, unconscious: bool = False, in_labour: bool = False,
	unaccompanied_minor: bool = False, deposit_requested: bool = False) -> List[Finding]:
	"""ECCIF contract: no deposits, no delay for ID/eligibility, no charges to
	unconscious patients, women in labour or unaccompanied minors."""
	out = []
	if not emergency:
		return out
	if deposit_requested:
		out.append(Finding("ECCIF_DEPOSIT", "block", "Deposits or guarantees cannot be demanded for emergency care"))
	if unconscious or in_labour or unaccompanied_minor:
		out.append(Finding("ECCIF_NO_CHARGE", "block", "This patient may not be charged for emergency care"))
	return out


# --------------------------------------------------------------------------- identity


def normalise_kenyan_phone(raw: str) -> Optional[str]:
	"""Returns +2547XXXXXXXX / +2541XXXXXXXX, or None if not a Kenyan mobile."""
	digits = re.sub(r"\D", "", raw or "")
	if digits.startswith("254"):
		digits = digits[3:]
	elif digits.startswith("0"):
		digits = digits[1:]
	if len(digits) == 9 and digits[0] in "71":
		return "+254" + digits
	return None


def valid_national_id(raw: str) -> bool:
	return bool(re.fullmatch(r"\d{6,9}", (raw or "").strip()))


REGULATORS = {
	"Doctor": ("KMPDC", "KMPDC"),
	"Dentist": ("KMPDC", "KMPDC"),
	"Clinical Officer": ("COC", "Clinical Officers Council"),
	"Nurse": ("NCK", "Nursing Council"),
	"Midwife": ("NCK", "Nursing Council"),
	"Pharmacy": ("PPB", "Pharmacy and Poisons Board"),
	"Pharmacist": ("PPB", "Pharmacy and Poisons Board"),
}


def regulator_for(cadre: str) -> tuple:
	return REGULATORS.get(cadre or "", ("KMPDC", "KMPDC"))


# --------------------------------------------------------------------------- frequencies


@dataclass
class Frequency:
	code: str
	doses_per_period: float
	period: float
	period_unit: str  # d | wk | mo
	hl7_code: Optional[str] = None
	when: Optional[str] = None
	stat: bool = False
	prn: bool = False

	def doses_for_days(self, days: int) -> float:
		if self.stat:
			return 1
		days_per_unit = {"d": 1, "wk": 7, "mo": 30}[self.period_unit]
		return round(self.doses_per_period * days / (self.period * days_per_unit), 4)

	def fhir_timing(self) -> Dict:
		if self.stat:
			return {"repeat": {"count": 1}}
		if self.prn:
			return {}
		t = {"repeat": {"frequency": int(self.doses_per_period), "period": self.period, "periodUnit": self.period_unit}}
		if self.when:
			t["repeat"]["when"] = [self.when]
		if self.hl7_code:
			t["code"] = {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/v3-GTSAbbreviation", "code": self.hl7_code}]}
		return t


FREQUENCIES = {
	"STAT": Frequency("STAT", 1, 1, "d", stat=True),
	"PRN": Frequency("PRN", 1, 1, "d", prn=True),
	"OD": Frequency("OD", 1, 1, "d", "QD"),
	"BD": Frequency("BD", 2, 1, "d", "BID"),
	"TID": Frequency("TID", 3, 1, "d", "TID"),
	"QID": Frequency("QID", 4, 1, "d", "QID"),
	"NOCTE": Frequency("NOCTE", 1, 1, "d", None, "HS"),
	"WEEKLY": Frequency("WEEKLY", 1, 1, "wk", "WK"),
	"MONTHLY": Frequency("MONTHLY", 1, 1, "mo", "MO"),
	"ALTERNATE DAYS": Frequency("ALTERNATE DAYS", 1, 2, "d", "QOD"),
}


def dispense_quantity(frequency: str, days: int, dose_units: float = 1) -> float:
	f = FREQUENCIES.get((frequency or "").upper().replace("ALTERNATIVE", "ALTERNATE"))
	if not f:
		raise ValueError(f"Unknown frequency {frequency}")
	if f.prn:
		raise ValueError("PRN quantity is set by the prescriber")
	import math

	return math.ceil(f.doses_for_days(days) * dose_units)
