"""Order safety & payer checks run while the doctor prescribes.

For every order line (drug, lab, radiology, procedure, therapy) the engine
answers three questions and returns structured issues the UI shows inline:

* Can we supply it?      stock in the dispensing warehouse
* Who pays for it?       payer plan rules (coverage %, co-pay, exclusions,
                          quantity / frequency limits, age, gender, required
                          ICD-11 diagnosis, pre-authorisation, policy validity)
* Is it safe / sensible? allergy match, duplicate order in the same encounter

Payer decision per line is one of ``Insurance``, ``Patient`` (cash) or
``Split`` (insurance pays a share, patient pays the co-pay). That decision is
what billing later uses to correct the payer automatically.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import icd11

INFO, WARN, BLOCK = "info", "warn", "block"

INSURANCE, PATIENT, SPLIT = "Insurance", "Patient", "Split"


@dataclass
class OrderLine:
	idx: int
	kind: str  # Drug | Lab | Radiology | Procedure | Therapy | Consultation
	item_code: str
	qty: float = 1
	rate: float = 0
	item_group: Optional[str] = None
	is_stock: bool = False
	warehouse: Optional[str] = None
	generic: Optional[str] = None  # active ingredient, for allergy matching
	preauth_number: Optional[str] = None
	override_reason: Optional[str] = None
	patient_pays: bool = False  # doctor/patient chose cash explicitly
	table: Optional[str] = None
	row_name: Optional[str] = None


@dataclass
class CoverageRule:
	applies_to_type: str  # Item | Item Group | Order Type
	applies_to: str
	excluded: bool = False
	coverage_pct: Optional[float] = None  # None -> plan default
	copay_amount: float = 0  # fixed amount per line
	copay_pct: Optional[float] = None
	max_qty_per_visit: float = 0
	frequency_days: int = 0
	max_claims_per_year: int = 0
	preauth_required: bool = False
	min_age: Optional[float] = None
	max_age: Optional[float] = None
	gender: Optional[str] = None
	required_icd_prefixes: List[str] = field(default_factory=list)

	@property
	def specificity(self) -> int:
		return {"Item": 3, "Item Group": 2, "Order Type": 1}.get(self.applies_to_type, 0)


@dataclass
class Plan:
	name: str
	payer: str
	mode: str = "Inclusion"  # Inclusion: only listed items covered | Exclusion: all except excluded
	default_coverage_pct: float = 100
	default_copay_pct: float = 0
	preauth_all: bool = False
	rules: List[CoverageRule] = field(default_factory=list)


@dataclass
class PatientPolicy:
	name: str
	plan: str
	valid_from: Optional[date]
	valid_till: Optional[date]
	active: bool = True

	def valid_on(self, d: date) -> bool:
		if not self.active:
			return False
		if self.valid_from and d < self.valid_from:
			return False
		if self.valid_till and d > self.valid_till:
			return False
		return True


@dataclass
class CheckContext:
	today: date
	age_years: Optional[float] = None
	gender: Optional[str] = None
	diagnoses: List[str] = field(default_factory=list)  # ICD-11 codes on the encounter
	allergies: Set[str] = field(default_factory=set)  # item codes / generics / groups, upper-cased
	stock: Dict[Tuple[str, str], float] = field(default_factory=dict)
	last_claim_dates: Dict[str, date] = field(default_factory=dict)
	claims_this_year: Dict[str, int] = field(default_factory=dict)
	policy: Optional[PatientPolicy] = None
	plan: Optional[Plan] = None
	stock_severity: str = WARN  # warn | block
	coverage_severity: str = WARN
	allergy_severity: str = BLOCK


@dataclass
class Issue:
	code: str
	severity: str
	message: str


@dataclass
class LineResult:
	idx: int
	item_code: str
	kind: str
	payer: str
	coverage_pct: float = 0
	copay_amount: float = 0
	issues: List[Issue] = field(default_factory=list)
	table: Optional[str] = None
	row_name: Optional[str] = None

	@property
	def blocking(self) -> bool:
		return any(i.severity == BLOCK for i in self.issues)

	def add(self, code, severity, message):
		self.issues.append(Issue(code, severity, message))


@dataclass
class CheckResult:
	lines: List[LineResult]

	@property
	def blocking(self) -> List[LineResult]:
		return [line for line in self.lines if line.blocking]

	@property
	def has_issues(self) -> bool:
		return any(line.issues for line in self.lines)

	def as_dict(self):
		return {
			"blocking": len(self.blocking),
			"lines": [
				{
					"idx": line.idx,
					"item_code": line.item_code,
					"kind": line.kind,
					"payer": line.payer,
					"coverage_pct": line.coverage_pct,
					"copay_amount": line.copay_amount,
					"table": line.table,
					"row_name": line.row_name,
					"issues": [vars(i) for i in line.issues],
				}
				for line in self.lines
			],
		}


def find_rule(plan: Plan, line: OrderLine) -> Optional[CoverageRule]:
	candidates = []
	for r in plan.rules:
		if r.applies_to_type == "Item" and r.applies_to == line.item_code:
			candidates.append(r)
		elif r.applies_to_type == "Item Group" and line.item_group and r.applies_to == line.item_group:
			candidates.append(r)
		elif r.applies_to_type == "Order Type" and r.applies_to == line.kind:
			candidates.append(r)
	if not candidates:
		return None
	return max(candidates, key=lambda r: r.specificity)


def _allergy_hit(line: OrderLine, allergies: Set[str]) -> Optional[str]:
	for key in (line.item_code, line.generic, line.item_group):
		if key and key.upper() in allergies:
			return key
	return None


def check_orders(lines: Iterable[OrderLine], ctx: CheckContext) -> CheckResult:
	results: List[LineResult] = []
	seen: Dict[str, int] = {}
	for line in lines:
		res = LineResult(line.idx, line.item_code, line.kind, PATIENT, table=line.table, row_name=line.row_name)

		# ---- safety
		hit = _allergy_hit(line, ctx.allergies) if line.kind == "Drug" else None
		if hit:
			res.add("ALLERGY", ctx.allergy_severity, f"Patient has a recorded allergy to {hit}")
		if line.item_code in seen:
			res.add("DUPLICATE", WARN, f"{line.item_code} already ordered on row {seen[line.item_code]}")
		else:
			seen[line.item_code] = line.idx

		# ---- stock
		if line.is_stock:
			if not line.warehouse:
				res.add("NO_WAREHOUSE", WARN, "No dispensing warehouse configured; stock not checked")
			else:
				available = float(ctx.stock.get((line.item_code, line.warehouse), 0) or 0)
				if available < float(line.qty or 0):
					sev = ctx.stock_severity
					msg = f"Only {available:g} available in {line.warehouse} (ordered {float(line.qty):g})"
					if available <= 0:
						msg += "; consider an alternative or external pharmacy"
					res.add("STOCK_SHORT", sev, msg)

		# ---- payer
		_apply_payer(line, res, ctx)

		# overrides downgrade blocking issues to warnings (audited via the reason)
		if line.override_reason:
			for i in res.issues:
				if i.severity == BLOCK and i.code != "ALLERGY":
					i.severity = WARN
					i.message += f" (overridden: {line.override_reason})"
				elif i.severity == BLOCK and i.code == "ALLERGY":
					i.severity = WARN
					i.message += f" (clinician override: {line.override_reason})"
		results.append(res)
	return CheckResult(results)


def _apply_payer(line: OrderLine, res: LineResult, ctx: CheckContext) -> None:
	plan, policy = ctx.plan, ctx.policy
	if line.patient_pays:
		res.payer = PATIENT
		res.add("CASH_BY_CHOICE", INFO, "Marked as patient-paid")
		return
	if not plan or not policy:
		res.payer = PATIENT
		return
	if not policy.valid_on(ctx.today):
		res.payer = PATIENT
		res.add("POLICY_INVALID", ctx.coverage_severity, f"Policy {policy.name} is not valid on {ctx.today}")
		return

	rule = find_rule(plan, line)
	not_covered_msg = f"{line.item_code} is not covered by {plan.name}; patient pays"

	if rule is None and plan.mode == "Inclusion":
		res.payer = PATIENT
		res.add("NOT_COVERED", ctx.coverage_severity, not_covered_msg)
		return
	if rule is not None and rule.excluded:
		res.payer = PATIENT
		res.add("EXCLUDED", ctx.coverage_severity, not_covered_msg + " (excluded)")
		return

	pct = plan.default_coverage_pct if (rule is None or rule.coverage_pct is None) else rule.coverage_pct
	copay_pct = plan.default_copay_pct if (rule is None or rule.copay_pct is None) else rule.copay_pct
	pct = max(0.0, min(100.0, float(pct) - float(copay_pct or 0)))

	if rule:
		reasons = []
		if rule.min_age is not None and ctx.age_years is not None and ctx.age_years < rule.min_age:
			reasons.append(f"minimum age {rule.min_age:g}")
		if rule.max_age is not None and ctx.age_years is not None and ctx.age_years > rule.max_age:
			reasons.append(f"maximum age {rule.max_age:g}")
		if rule.gender and ctx.gender and rule.gender.lower() != ctx.gender.lower():
			reasons.append(f"{rule.gender} only")
		if reasons:
			res.payer = PATIENT
			res.add("ELIGIBILITY", ctx.coverage_severity, f"Not covered: {', '.join(reasons)}")
			return
		if rule.required_icd_prefixes and not icd11.any_matches(ctx.diagnoses, rule.required_icd_prefixes):
			res.payer = PATIENT
			res.add(
				"DIAGNOSIS_REQUIRED",
				ctx.coverage_severity,
				"Covered only with diagnosis " + ", ".join(rule.required_icd_prefixes) + "; add the ICD-11 code or patient pays",
			)
			return
		if rule.max_qty_per_visit and float(line.qty or 0) > rule.max_qty_per_visit:
			res.add(
				"QTY_LIMIT",
				WARN,
				f"Plan covers max {rule.max_qty_per_visit:g} per visit; excess will be billed to patient",
			)
		last = ctx.last_claim_dates.get(line.item_code)
		if rule.frequency_days and last and ctx.today < last + timedelta(days=rule.frequency_days):
			res.payer = PATIENT
			res.add(
				"FREQUENCY_LIMIT",
				ctx.coverage_severity,
				f"Last claimed {last}; plan allows once every {rule.frequency_days} days",
			)
			return
		if rule.max_claims_per_year and ctx.claims_this_year.get(line.item_code, 0) >= rule.max_claims_per_year:
			res.payer = PATIENT
			res.add("ANNUAL_LIMIT", ctx.coverage_severity, f"Annual claim limit ({rule.max_claims_per_year}) reached")
			return
		res.copay_amount = float(rule.copay_amount or 0)

	if (plan.preauth_all or (rule and rule.preauth_required)) and not line.preauth_number:
		res.add("PREAUTH_REQUIRED", WARN, "Pre-authorisation number required before billing the payer")

	res.coverage_pct = pct
	if pct <= 0:
		res.payer = PATIENT
	elif pct >= 100 and not res.copay_amount:
		res.payer = INSURANCE
	else:
		res.payer = SPLIT
