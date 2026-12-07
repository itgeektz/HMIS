"""Kenya terminology rules (KNHTS / DHA terminology server).

Map once on the master; the code then travels with every order, record and
claim. Each use has one required code system:

  diagnosis           ICD-11                (required)
  prescription        HPT generic  GE…      (required, generic-products-vs)
  allergy             HPT active   AC…      (required, active-components-vs)
  dispensing          HPT product  PH…      (with PPB registration)
  lab / radiology     LOINC                 (preferred)
  procedure           ICHI                  (preferred)
  claim line          SHA / PMF intervention code (required by SHA)
  classification      ATC                   (reporting, class alerts, AMR)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

ICD11, HPT_GE, HPT_AC, HPT_PH, LOINC, ICHI, SHA, ATC = "ICD-11", "HPT-GE", "HPT-AC", "HPT-PH", "LOINC", "ICHI", "SHA", "ATC"

PATTERNS = {
	HPT_GE: re.compile(r"^GE\d{4,6}$"),
	HPT_AC: re.compile(r"^AC\d{4,6}$"),
	HPT_PH: re.compile(r"^PH\d{4,7}$"),
	LOINC: re.compile(r"^\d{1,7}-\d$"),
	ICHI: re.compile(r"^[A-Z]{3}\.[A-Z]{2}\.[A-Z]{2}$"),
	SHA: re.compile(r"^(SHA|PMF)-\d{2}-(\d{3}|SC-\d{2})$"),
	ATC: re.compile(r"^[A-Z](\d{2}([A-Z]([A-Z](\d{2})?)?)?)?$"),
}

USE_SYSTEM = {
	"diagnosis": ICD11,
	"prescription": HPT_GE,
	"allergy": HPT_AC,
	"dispense": HPT_PH,
	"lab": LOINC,
	"radiology": LOINC,
	"procedure": ICHI,
	"claim": SHA,
	"classification": ATC,
}

REQUIRED_USES = {"diagnosis", "prescription", "allergy", "claim"}

NO_CODE_REASONS = (
	"Included in per diem",
	"Included in case rate",
	"Included in package",
	"Not covered by scheme",
	"No standard code (requested via KNHTS)",
	"No charge",
	"Not a clinical item",
)

# SHA "Others" buckets that must never be used as an automatic fallback
FALLBACK_CODES = {"SHA-12-021", "PMF-12-005"}

EXACT, BROADER, NARROWER, RELATED = "exact", "broader", "narrower", "related"


def valid_code(system: str, code: str) -> bool:
	if system == ICD11:
		from .icd11 import is_valid

		return is_valid(code)
	pat = PATTERNS.get(system)
	return bool(pat and pat.match((code or "").strip().upper()))


@dataclass
class Mapping:
	local_item: str
	system: str
	code: Optional[str]
	relationship: str = EXACT
	status: str = "Draft"  # Draft | Reviewed | Approved | Retired
	mapped_by: Optional[str] = None
	reviewed_by: Optional[str] = None
	setting: str = "Both"  # OP | IP | Both (SHA only)
	scheme: str = "Any"  # UHC | PMF | ECCIF | Any (SHA only)
	no_code_reason: Optional[str] = None
	rule: Optional[str] = None  # e.g. "distance_km<=25:SHA-01-001;>25:SHA-01-002"
	unit: Optional[str] = None  # LOINC result unit the code implies
	local_name: str = ""
	allow_fallback: bool = False


def validate_mapping(mp: Mapping) -> List[str]:
	errs = []
	if not mp.code and not mp.rule:
		if not mp.no_code_reason:
			errs.append("Either a code, a rule or a no-code reason is required")
		elif mp.no_code_reason not in NO_CODE_REASONS:
			errs.append(f"No-code reason must be one of: {', '.join(NO_CODE_REASONS)}")
	if mp.code and not valid_code(mp.system, mp.code):
		errs.append(f"{mp.code} is not a valid {mp.system} code")
	if mp.system == SHA and mp.code in FALLBACK_CODES and not mp.allow_fallback:
		errs.append(f"{mp.code} is an 'Others' bucket (outpatient capitation); map the real service or give a no-code reason")
	if mp.status == "Approved":
		if not mp.reviewed_by:
			errs.append("Approved mappings need a reviewer")
		elif mp.reviewed_by == mp.mapped_by:
			errs.append("Reviewer must be a different person from the mapper (maker-checker)")
	if mp.system == HPT_GE and mp.local_name and not re.search(r"\d", mp.local_name):
		errs.append("HPT generic (GE) codes need a strength-level item; map ATC/AC on the generic name instead")
	if mp.system != SHA and (mp.setting != "Both" or mp.scheme != "Any"):
		errs.append("Setting/scheme only apply to SHA mappings; clinical codes are mapped once")
	if mp.rule:
		try:
			parse_rule(mp.rule)
		except ValueError as e:
			errs.append(str(e))
	return errs


def parse_rule(rule: str) -> List[tuple]:
	"""'distance_km<=25:SHA-01-001;>25:SHA-01-002' -> [(op, value, code), ...]"""
	m = re.match(r"^(\w+)(.*)$", rule.strip())
	if not m:
		raise ValueError(f"Bad rule {rule}")
	var, rest = m.group(1), m.group(2)
	out = []
	for part in rest.split(";"):
		mm = re.match(r"^\s*(<=|>=|<|>|=)\s*([\d.]+)\s*:\s*(\S+)\s*$", part)
		if not mm:
			raise ValueError(f"Bad rule clause '{part}' in {rule}")
		out.append((var, mm.group(1), float(mm.group(2)), mm.group(3)))
	return out


def _cmp(op, a, b):
	return {"<=": a <= b, ">=": a >= b, "<": a < b, ">": a > b, "=": a == b}[op]


@dataclass
class Resolution:
	code: Optional[str]
	reason: str


def resolve_sha(mappings: Sequence[Mapping], setting: str, scheme: str, facts: Dict[str, float] = None) -> Resolution:
	"""Pick the SHA code for a billed item from approved mappings, keyed by
	visit setting and scheme; rule-based rows use facts like distance_km."""
	facts = facts or {}
	cands = [mp for mp in mappings if mp.system == SHA and mp.status == "Approved"]
	cands = [mp for mp in cands if mp.setting in ("Both", setting) and mp.scheme in ("Any", scheme)]
	if not cands:
		return Resolution(None, f"No approved SHA mapping for {setting.lower()} / {scheme}")
	cands.sort(key=lambda mp: (mp.setting == "Both", mp.scheme == "Any"))  # most specific first
	mp = cands[0]
	if mp.rule:
		for var, op, val, code in parse_rule(mp.rule):
			if var not in facts:
				return Resolution(None, f"Capture {var} to choose the SHA code")
			if _cmp(op, float(facts[var]), val):
				return Resolution(code, f"Rule {var}{op}{val:g}")
		return Resolution(None, "No rule clause matched")
	if not mp.code:
		return Resolution(None, mp.no_code_reason or "No code")
	return Resolution(mp.code, "Mapped")


def unit_mismatch(mp: Mapping, result_unit: Optional[str]) -> Optional[str]:
	if mp.system != LOINC or not mp.unit or not result_unit:
		return None
	norm = lambda u: u.replace(" ", "").lower()
	if norm(mp.unit) != norm(result_unit):
		return f"LOINC {mp.code} implies {mp.unit}; result reported in {result_unit}. Use the code for that unit."
	return None


@dataclass
class CoverageReport:
	total: int
	mapped: int
	no_code: int
	unmapped: List[str] = field(default_factory=list)

	@property
	def pct(self) -> float:
		return round(100 * (self.mapped + self.no_code) / self.total, 1) if self.total else 100.0


def coverage(items: Sequence[str], mappings: Sequence[Mapping], system: str) -> CoverageReport:
	by_item = {}
	for mp in mappings:
		if mp.system == system and mp.status == "Approved":
			by_item[mp.local_item] = mp
	mapped = sum(1 for i in items if i in by_item and (by_item[i].code or by_item[i].rule))
	no_code = sum(1 for i in items if i in by_item and not (by_item[i].code or by_item[i].rule))
	return CoverageReport(len(items), mapped, no_code, [i for i in items if i not in by_item])
