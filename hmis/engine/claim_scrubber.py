"""Pre-submission claim scrubber: catches what SHA would reject, short-pay or
treat as abuse, and tells staff the amount at risk. Run before every
preview/submit; blocks submission on any 'block' finding unless a checker
records an override (maker-checker)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import List, Optional, Sequence, Set

from .dha_rules import Finding

RENDERED, NOT_PROCESSED, CANCELLED, PENDING = "rendered", "not_processed", "cancelled", "pending"

# the only documents staff upload by hand; everything else MedX/HMIS attaches itself
MANUAL_DOC_TYPES = {"CLAIM_FORM", "PREAUTH_FORM", "BIRTH_NOTIFICATION"}


@dataclass
class ScrubLine:
	key: str
	code: str  # SHA intervention / item code
	qty: float
	unit_price: float
	tariff_unit: Optional[float] = None
	service_status: str = RENDERED  # rendered | not_processed | cancelled | pending
	needs_preauth: bool = False
	preauth_status: Optional[str] = None  # FINALISED | ACTIVE | ...
	mapped: bool = True
	inside_package_of: Optional[str] = None  # code of package/case rate that already pays for it
	service_date: Optional[datetime] = None


@dataclass
class ScrubDoctor:
	name: str
	licence_active: bool
	regulator: str = "KMPDC"


@dataclass
class ClaimDraft:
	claim_type: str  # OUTPATIENT | INPATIENT | EMERGENCY
	lines: List[ScrubLine]
	diagnoses: List[str]
	doctors: List[ScrubDoctor]
	attachments: Set[str]
	required_docs: Set[str] = field(default_factory=set)
	consent_token_valid: bool = True
	visit_start: Optional[datetime] = None
	visit_end: Optional[datetime] = None
	is_alive: bool = True
	discharge_reason: Optional[str] = None
	shr_confirmed: bool = True
	deadline: Optional[datetime] = None
	now: Optional[datetime] = None
	beneficiary_identified: bool = True
	reason_for_unknown_patient: Optional[str] = None
	duplicate_of: Optional[str] = None
	capitation_only: bool = False


@dataclass
class ScrubResult:
	findings: List[Finding]

	@property
	def blocking(self) -> List[Finding]:
		return [f for f in self.findings if f.severity == "block"]

	@property
	def amount_at_risk(self) -> float:
		return round(sum(f.amount_at_risk for f in self.findings), 2)

	@property
	def passed(self) -> bool:
		return not self.blocking


def scrub(c: ClaimDraft) -> ScrubResult:
	f: List[Finding] = []
	add = f.append
	total = sum(ln.qty * ln.unit_price for ln in c.lines)

	if not c.lines and not c.capitation_only:
		add(Finding("NO_LINES", "block", "Claim has no lines"))
	if not c.diagnoses:
		add(Finding("NO_DIAGNOSIS", "block", "At least one ICD-11 diagnosis is required", total))
	if not c.doctors:
		add(Finding("NO_CLAIM_DOCTOR", "block", "Attach the claim doctor", total))
	for d in c.doctors:
		if not d.licence_active:
			add(Finding("DOCTOR_LICENCE", "block", f"{d.name}: no active licence with {d.regulator} in the Health Worker Registry", total))
	if not c.consent_token_valid:
		add(Finding("CONSENT_EXPIRED", "block", "Claim consent token is not valid; refresh consent before submitting"))
	if not c.is_alive and (c.discharge_reason or "").upper() != "DECEASED":
		add(Finding("DECEASED_REASON", "block", "Patient is deceased: discharge reason must be DECEASED"))
	if c.claim_type == "EMERGENCY" and not c.beneficiary_identified and not c.reason_for_unknown_patient:
		add(Finding("UNKNOWN_PATIENT_REASON", "block", "Unidentified emergency patient: give reason_for_unknown_patient"))
	if c.duplicate_of:
		add(Finding("DUPLICATE_CLAIM", "block", f"Overlaps claim {c.duplicate_of} for the same patient and intervention", total))

	missing_docs = c.required_docs - c.attachments
	for doc in sorted(missing_docs):
		manual = doc in MANUAL_DOC_TYPES
		add(Finding("MISSING_DOC", "block", f"Missing {doc} ({'upload the signed form' if manual else 'HMIS should attach it automatically: check the source record'})"))

	seen = {}
	for ln in c.lines:
		amount = ln.qty * ln.unit_price
		if ln.service_status in (NOT_PROCESSED, CANCELLED):
			add(Finding("NOT_RENDERED", "block", f"{ln.code}: service {ln.service_status.replace('_', ' ')} — remove it before submission (billing a service not given breaches the SHA contract)", amount))
		elif ln.service_status == PENDING:
			add(Finding("RESULT_PENDING", "warn", f"{ln.code}: result/administration not yet recorded", 0))
		if ln.needs_preauth and ln.preauth_status != "FINALISED":
			add(Finding("PREAUTH_NOT_FINAL", "block", f"{ln.code}: preauth is {ln.preauth_status or 'missing'}; lines need a FINALISED preauth", amount))
		if ln.tariff_unit is not None and ln.unit_price > ln.tariff_unit + 0.005:
			excess = (ln.unit_price - ln.tariff_unit) * ln.qty
			add(Finding("ABOVE_TARIFF", "block", f"{ln.code}: price {ln.unit_price:g} above SHA tariff {ln.tariff_unit:g}; send tariff, move {excess:g} to the next payer", excess))
		if not ln.mapped:
			add(Finding("UNMAPPED", "block", f"{ln.code}: item has no approved SHA mapping", amount))
		if ln.inside_package_of:
			add(Finding("UNBUNDLED", "block", f"{ln.code} is paid inside {ln.inside_package_of}; bill it at zero or not at all", amount))
		if ln.service_date and c.visit_start and ln.service_date < c.visit_start:
			add(Finding("BEFORE_VISIT", "block", f"{ln.code}: service date before the visit started", amount))
		if ln.service_date and c.visit_end and ln.service_date > c.visit_end:
			add(Finding("AFTER_VISIT", "block", f"{ln.code}: service date after the visit ended", amount))
		k = (ln.code, ln.service_date.date() if ln.service_date else None)
		if k in seen and ln.code not in _MULTI_ALLOWED:
			add(Finding("DUPLICATE_LINE", "warn", f"{ln.code} billed twice on the same day (rows {seen[k]} and {ln.key})", amount))
		seen.setdefault(k, ln.key)

	if not c.shr_confirmed:
		add(Finding("SHR_PENDING", "warn", "Clinical record not yet confirmed in the SHR (24-hour rule)"))
	if c.deadline and c.now:
		hours = (c.deadline - c.now).total_seconds() / 3600
		if hours < 0:
			add(Finding("DEADLINE_PASSED", "block", "Submission deadline has passed; claim will be rejected as late", total))
		elif hours < 24:
			add(Finding("DEADLINE_NEAR", "warn", f"Submission deadline in {hours:.0f} hours"))
	return ScrubResult(f)


# codes legitimately billed more than once per day (e.g. dialysis sessions are per visit,
# so this list is for per-unit items like consumables); keep configurable from the adapter
_MULTI_ALLOWED: Set[str] = set()


def set_multi_allowed(codes: Sequence[str]) -> None:
	_MULTI_ALLOWED.clear()
	_MULTI_ALLOWED.update(codes)
