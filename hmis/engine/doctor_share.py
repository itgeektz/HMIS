"""Doctor share: rules, policy layers, share lines, adjustments and payout.
Pure python, no Frappe imports.

Four questions per rule: what amount (eligible base), what rate (% or fixed),
what is deducted (collection fee, tax, recoveries, retention) and what event
makes it payable (billing, collection, billing with clawback).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple


class RuleStop(Exception):
	pass


def m(x) -> Decimal:
	return Decimal(str(x or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# roles on a bill line
ORDERING, AUTHORISING, REFERRED, REFERRING, PERFORMING, ATTENDING = "Ordering", "Authorising", "Referred", "Referring", "Performing", "Attending"
ROLES = (PERFORMING, ATTENDING, REFERRED, AUTHORISING, ORDERING, REFERRING)
# payable triggers
BILLING, COLLECTION, CLAWBACK = "Billing", "Collection", "Billing with Clawback"
PAYER_TYPES = ("Cash", "Insurer", "SHA", "Corporate")
# line states
ACCRUED, PAYABLE, HELD, PAID, ADJUSTED, REVERSED = "Accrued", "Payable", "Held", "Paid", "Adjusted", "Reversed"


# =========================================================================== policy layers

LAYER_ORDER = ("Global", "Country", "Facility", "Contract")

NEUTRAL: Dict[str, object] = {
	"referral_share": "Off", "referral_value": 0,
	"ordering_share": "Off", "ordering_value": 0, "ordering_kinds": "Lab,Radiology,Medication",
	"default_base": "Item",
	"collection_fee_on": "None", "collection_fee_pct": 0,
	"trigger_cash": BILLING, "trigger_insurer": BILLING, "trigger_sha": BILLING, "trigger_corporate": BILLING,
	"evidence_required": 0,
	"discount_reduces_base": "All",  # All | Marked at billing | None
	"absent_role_goes_to": "Hospital",
	"clawback_enabled": 0, "clawback_cap_pct": 0, "dispute_days": 30, "clawback_age_months": 12,
	"rejection_decision": "Single approver",
	"tax_type": "None", "tax_resident_pct": 0, "tax_nonresident_pct": 0, "tax_threshold": 0,
	"retention_pct": 0, "retention_months": 0, "notice_retention_pct": 0,
	"bad_debt_days": 0, "bad_debt_action": "Write off",  # Write off | Recover automatically | Review manually
	"supervised_share_to": "Supervisor",
	"payout_cycle": "Monthly",
}


@dataclass
class Layer:
	layer: str  # Global | Country | Facility | Contract
	values: Dict[str, object]
	locked: Set[str] = field(default_factory=set)
	effective_from: Optional[date] = None
	name: str = ""


def resolve_policy(layers: Sequence[Layer], on: date) -> Tuple[Dict[str, object], Dict[str, str]]:
	"""Merge layers general → specific. A lower layer overrides a key unless a
	higher layer locked it. For each layer kind the newest version effective on
	``on`` is used. Returns (values, provenance key → layer name)."""
	pick: Dict[str, Layer] = {}
	for ly in layers:
		if ly.effective_from and ly.effective_from > on:
			continue
		cur = pick.get(ly.layer)
		if not cur or (ly.effective_from or date.min) > (cur.effective_from or date.min):
			pick[ly.layer] = ly
	out = dict(NEUTRAL)
	prov = {k: "neutral" for k in out}
	locked: Set[str] = set()
	for kind in LAYER_ORDER:
		ly = pick.get(kind)
		if not ly:
			continue
		for k, v in ly.values.items():
			if v in (None, ""):
				continue
			if k in locked:
				continue
			out[k] = v
			prov[k] = ly.name or kind
		locked |= set(ly.locked)
	return out, prov


def trigger_for(policy: Dict[str, object], payer_type: str) -> str:
	return str(policy.get(f"trigger_{(payer_type or 'Cash').lower()}") or BILLING)


# =========================================================================== rules


@dataclass
class Split:
	label: str  # sub-role: Surgeon, Anaesthetist, Assistant ...
	kind: str  # "Percent of fee" | "Percent of lead" | "Fixed"
	value: float
	lead: bool = False


@dataclass
class Rule:
	name: str
	role: str = PERFORMING
	applies_to_type: str = "All"  # All | Item | Item Group | Order Type | Package
	applies_to: str = ""
	payer_type: str = "Any"
	practitioner: Optional[str] = None
	department: Optional[str] = None
	value_type: str = "Percent"  # Percent | Fixed
	value: float = 0
	base: str = "Item"  # Item | Whole Bill | Package
	eligible_pct: float = 100  # professional-fee part of the line
	splits: List[Split] = field(default_factory=list)
	trigger: Optional[str] = None  # overrides the policy trigger
	priority: int = 0
	effective_from: Optional[date] = None
	effective_till: Optional[date] = None

	def specificity(self) -> tuple:
		t = {"Package": 4, "Item": 3, "Item Group": 2, "Order Type": 1, "All": 0}.get(self.applies_to_type, 0)
		return (self.priority, 1 if self.practitioner else 0, t, 1 if self.payer_type != "Any" else 0, 1 if self.department else 0)


@dataclass
class Doctor:
	practitioner: str
	sub_role: Optional[str] = None  # Surgeon / Anaesthetist / Assistant / Endoscopist ...
	engagement: str = "Visiting"  # Employee | Full-time Consultant | Visiting | Resident
	supervisor: Optional[str] = None


@dataclass
class BillLine:
	key: str
	item_code: str
	qty: float
	amount: float  # this payer's portion of the line
	payer_type: str = "Cash"
	payer_key: Optional[str] = None
	item_group: Optional[str] = None
	kind: Optional[str] = None  # Consultation | Lab | Radiology | Procedure | Medication | Ward Round ...
	package: Optional[str] = None
	department: Optional[str] = None
	doctors: Dict[str, List[Doctor]] = field(default_factory=dict)
	discount: float = 0  # discount already taken off ``amount``
	discount_by_doctor: bool = False  # billing marked this discount as adjusting the doctor's share
	evidence_ok: bool = True
	referral_source: Optional[str] = None
	bill: Optional[str] = None  # groups lines for whole-bill rules
	service_date: Optional[date] = None


@dataclass
class ShareCalc:
	line_key: str
	practitioner: str
	role: str
	sub_role: Optional[str]
	payer_type: str
	payer_key: Optional[str]
	eligible: Decimal
	rate_type: str
	rate: float
	gross: Decimal
	trigger: str
	rule: Optional[str]
	evidence_ok: bool
	note: str = ""


def _matches(r: Rule, line: BillLine, role: str, practitioner: str, on: Optional[date]) -> bool:
	if r.role != role:
		return False
	if on and ((r.effective_from and r.effective_from > on) or (r.effective_till and r.effective_till < on)):
		return False
	if r.practitioner and r.practitioner != practitioner:
		return False
	if r.department and r.department != line.department:
		return False
	if r.payer_type not in ("Any", "", None) and r.payer_type != line.payer_type:
		return False
	t, v = r.applies_to_type, r.applies_to
	if t == "Item" and v != line.item_code:
		return False
	if t == "Item Group" and v != line.item_group:
		return False
	if t == "Order Type" and v != line.kind:
		return False
	if t == "Package" and v != line.package:
		return False
	return True


def match_rule(rules: Iterable[Rule], line: BillLine, role: str, practitioner: str, on: Optional[date] = None) -> Optional[Rule]:
	c = [r for r in rules if _matches(r, line, role, practitioner, on)]
	return max(c, key=lambda r: r.specificity()) if c else None


def eligible_amount(line: BillLine, rule: Rule, policy: Dict[str, object]) -> Decimal:
	base = Decimal(str(line.amount))
	mode = policy.get("discount_reduces_base", "All")
	if line.discount and (mode == "None" or (mode in ("Marked at billing", "Doctor-approved only") and not line.discount_by_doctor)):
		base += Decimal(str(line.discount))  # the hospital's discount does not cut the doctor's base
	return m(base * Decimal(str(rule.eligible_pct if rule.eligible_pct not in (None, "") else 100)) / 100)


def _fee(rule: Rule, eligible: Decimal, qty: float) -> Decimal:
	if rule.value_type == "Fixed":
		return m(Decimal(str(rule.value)) * Decimal(str(qty or 1)) * (1 if eligible >= 0 else -1))
	return m(eligible * Decimal(str(rule.value)) / 100)


def split_fee(rule: Rule, fee: Decimal, present: Dict[str, str], policy: Dict[str, object]) -> Dict[str, Decimal]:
	"""Divide one procedure fee between the team. ``present`` = sub_role → practitioner.
	A missing role's part goes to the hospital or to the lead, as the policy says."""
	if not rule.splits:
		return {}
	lead = next((s for s in rule.splits if s.lead), rule.splits[0])
	parts: Dict[str, Decimal] = {}
	lead_amt = m(fee * Decimal(str(lead.value)) / 100) if lead.kind == "Percent of fee" else m(Decimal(str(lead.value)))
	for s in rule.splits:
		if s is lead:
			amt = lead_amt
		elif s.kind == "Percent of fee":
			amt = m(fee * Decimal(str(s.value)) / 100)
		elif s.kind == "Percent of lead":
			amt = m(lead_amt * Decimal(str(s.value)) / 100)
		else:
			amt = m(Decimal(str(s.value)))
		parts[s.label] = amt
	missing = [k for k in parts if k not in present]
	if missing and policy.get("absent_role_goes_to") == "Lead" and lead.label in present:
		for k in missing:
			parts[lead.label] += parts[k]
	for k in missing:
		parts.pop(k)
	return parts


def compute(lines: Sequence[BillLine], rules: Sequence[Rule], policy: Dict[str, object], on: Optional[date] = None) -> List[ShareCalc]:
	rules = list(rules)
	out: List[ShareCalc] = []
	whole_done: Set[Tuple[str, str, str]] = set()
	for line in lines:
		trig_default = trigger_for(policy, line.payer_type)
		for role in ROLES:
			docs = line.doctors.get(role) or []
			if not docs:
				continue
			if role == REFERRING:
				out += _switch_share(line, docs, role, rules, policy, "referral", on, trig_default)
				continue
			if role == ORDERING:
				# the doctor's own consult/procedure is a performing line; ordering share is a switch for tests, drugs, scans
				kinds = {k.strip() for k in str(policy.get("ordering_kinds") or "").split(",") if k.strip()}
				if line.kind in kinds:
					out += _switch_share(line, docs, role, rules, policy, "ordering", on, trig_default)
				continue
			sub_present = {d.sub_role: d.practitioner for d in docs if d.sub_role}
			first = docs[0]
			rule = match_rule(rules, line, role, first.practitioner, on)
			if not rule:
				continue
			trig = rule.trigger or trig_default
			if rule.base == "Whole Bill":
				key = (line.bill or line.key, rule.name, first.practitioner)
				if key in whole_done:
					continue
				whole_done.add(key)
				same = [ln for ln in lines if (ln.bill or ln.key) == (line.bill or line.key) and ln.payer_type == line.payer_type]
				eligible = m(sum(eligible_amount(ln, rule, policy) for ln in same))
			else:
				eligible = eligible_amount(line, rule, policy)
			fee = _fee(rule, eligible, line.qty)
			if rule.value_type == "Percent":
				fee = min(fee, eligible) if eligible >= 0 else max(fee, eligible)
			if rule.splits:
				for label, amt in split_fee(rule, fee, sub_present, policy).items():
					d = next(x for x in docs if x.sub_role == label)
					who, note = _supervision(d, policy)
					if who and amt:
						out.append(ShareCalc(line.key, who, role, label, line.payer_type, line.payer_key, eligible, rule.value_type, rule.value, amt, trig, rule.name, line.evidence_ok, note))
				continue
			for d in docs:
				who, note = _supervision(d, policy)
				if who and fee:
					amt = fee if len(docs) == 1 else m(fee / len(docs))
					out.append(ShareCalc(line.key, who, role, d.sub_role, line.payer_type, line.payer_key, eligible, rule.value_type, rule.value, amt, trig, rule.name, line.evidence_ok, note))
	return out


def _switch_share(line, docs, role, rules, policy, prefix, on, trig_default) -> List[ShareCalc]:
	"""Referral and ordering shares: a matching rule wins; otherwise the policy switch."""
	out = []
	for d in docs:
		rule = match_rule(rules, line, role, d.practitioner, on)
		if rule:
			eligible = eligible_amount(line, rule, policy)
			fee = _fee(rule, eligible, line.qty)
			if fee:
				out.append(ShareCalc(line.key, d.practitioner, role, None, line.payer_type, line.payer_key, eligible, rule.value_type, rule.value, fee,
					rule.trigger or trig_default, rule.name, True))
			continue
		mode = policy.get(f"{prefix}_share", "Off")
		if mode == "Off":
			continue
		eligible = m(line.amount)
		val = float(policy.get(f"{prefix}_value") or 0)
		fee = m(eligible * Decimal(str(val)) / 100) if mode == "Percent" else m(Decimal(str(val)) * Decimal(str(line.qty or 1)))
		if fee:
			out.append(ShareCalc(line.key, d.practitioner, role, None, line.payer_type, line.payer_key, eligible, "Percent" if mode == "Percent" else "Fixed", val, fee,
				trig_default, None, True, f"{prefix} share from policy"))
	return out


def _supervision(d: Doctor, policy) -> Tuple[Optional[str], str]:
	"""A resident/MO working under supervision: share goes to the supervisor, the hospital or the resident."""
	if d.engagement != "Resident":
		return d.practitioner, ""
	to = policy.get("supervised_share_to", "Supervisor")
	if to == "Supervisor" and d.supervisor:
		return d.supervisor, f"done by resident {d.practitioner} under supervision"
	if to == "Hospital" or (to == "Supervisor" and not d.supervisor):
		return None, ""
	return d.practitioner, ""


# =========================================================================== states and realisation


def realised(trigger: str, gross: Decimal, billed: Decimal, collected: Decimal) -> Decimal:
	"""How much of a share line is payable now."""
	gross, billed, collected = m(gross), m(billed), m(collected)
	if trigger in (BILLING, CLAWBACK):
		return gross
	if billed == 0:
		return m(0)
	frac = max(Decimal(0), min(Decimal(1), collected / billed))
	return m(gross * frac)


def state_for(trigger: str, realised_amt: Decimal, gross: Decimal, evidence_ok: bool, held: bool, paid: Decimal = Decimal(0)) -> str:
	if held:
		return HELD
	if not evidence_ok:
		return ACCRUED
	if m(paid) and m(paid) >= m(gross):
		return PAID
	return PAYABLE if m(realised_amt) > m(paid) else ACCRUED


def short_payment_delta(gross: Decimal, billed: Decimal, approved: Decimal) -> Decimal:
	"""Recalculate a share on what the payer approved (pro rata). Negative = reduce."""
	billed = m(billed)
	if billed == 0:
		return m(0)
	return m(m(gross) * m(approved) / billed - m(gross))


@dataclass
class ReasonCode:
	code: str
	cause: str  # Hospital | Doctor


def rejection_action(reason: ReasonCode) -> str:
	return "Absorb" if reason.cause == "Hospital" else "Adjust"


def decision_effective(status: str, notified_on: Optional[date], today: date, dispute_days: int) -> bool:
	"""Only an agreed or time-expired decision creates an adjustment."""
	if status == "Accepted":
		return True
	if status == "Notified" and notified_on and today > notified_on + timedelta(days=int(dispute_days or 0)):
		return True
	return False


# =========================================================================== payout


@dataclass
class PayLine:
	name: str
	payer_type: str
	amount: Decimal  # what this payout pays for the line (realised - already paid)
	unrealised: bool = False  # paid on billing before the payer paid


@dataclass
class Recovery:
	name: str
	amount: Decimal  # positive number to recover
	created: date
	effective: bool = True  # agreed or dispute window expired


@dataclass
class RetentionHeld:
	name: str
	amount: Decimal
	held_on: date


@dataclass
class Statement:
	gross: Decimal
	recoveries_applied: List[Tuple[str, Decimal]]
	recoveries_carried: List[Tuple[str, Decimal]]
	collection_fee: Decimal
	taxable: Decimal
	tax: Decimal
	retention: Decimal
	retention_released: List[Tuple[str, Decimal]]
	net: Decimal
	unrealised: Decimal
	expired_recoveries: List[str]


def payout(lines: Sequence[PayLine], recoveries: Sequence[Recovery], policy: Dict[str, object], *, today: date, resident: bool = True,
	employee: bool = False, on_notice: bool = False, retention_held: Sequence[RetentionHeld] = (), exited: bool = False,
	tax_rule: Optional["TaxRule"] = None, has_pin: bool = True, period_taxable_before=0, period_tax_before=0,
	lower_rate: Optional[float] = None) -> Statement:
	"""Payable − recoveries (capped) − collection fee − tax − retention = net.
	Example: share 8,000, fee 3% and WHT 5% → 240 + 400 → net 7,360."""
	gross = m(sum(m(x.amount) for x in lines))
	fee_on = policy.get("collection_fee_on", "None")
	fee_pct = Decimal(str(policy.get("collection_fee_pct") or 0))
	fee_base = Decimal(0)
	for x in lines:
		ins = x.payer_type != "Cash"
		if fee_on == "Both" or (fee_on == "Cash" and not ins) or (fee_on == "Insurance" and ins):
			fee_base += m(x.amount)
	fee = m(max(Decimal(0), fee_base) * fee_pct / 100)

	applied, carried, expired = [], [], []
	if policy.get("clawback_enabled"):
		age_limit = int(policy.get("clawback_age_months") or 0)
		cap = m(max(Decimal(0), gross - fee) * Decimal(str(policy.get("clawback_cap_pct") or 0)) / 100) if not exited else m(10**12)
		room = cap
		for r in sorted(recoveries, key=lambda x: x.created):
			if age_limit and (today - r.created).days > age_limit * 30.4:
				expired.append(r.name)
				continue
			if not r.effective:
				carried.append((r.name, m(r.amount)))
				continue
			take = min(m(r.amount), room)
			if take > 0:
				applied.append((r.name, take))
				room -= take
			if m(r.amount) - take > 0:
				carried.append((r.name, m(r.amount) - take))
	rec_total = m(sum(a for _n, a in applied))
	taxable = m(max(Decimal(0), gross - rec_total))
	tax = Decimal(0)
	tax_note, tax_rate = "", None
	if tax_rule is not None:
		tr = compute_tax(tax_rule, taxable, today, resident=resident, has_pin=has_pin, employee=employee,
			period_taxable_before=period_taxable_before, period_tax_before=period_tax_before, lower_rate=lower_rate)
		tax, tax_note, tax_rate = tr.tax, tr.note, tr.rate
	elif policy.get("tax_type") not in (None, "", "None") and not employee:
		rate = Decimal(str(policy.get("tax_resident_pct") if resident else policy.get("tax_nonresident_pct") or 0))
		thr = m(policy.get("tax_threshold") or 0)
		if taxable >= thr:
			tax = m(taxable * rate / 100)
	ret_pct = Decimal(str(policy.get("notice_retention_pct") if on_notice and policy.get("notice_retention_pct") else policy.get("retention_pct") or 0))
	retention = m(max(Decimal(0), gross - rec_total) * ret_pct / 100) if not exited else m(0)
	released = []
	months = int(policy.get("retention_months") or 0)
	for h in retention_held:
		if exited or (months and (today - h.held_on).days >= months * 30.4):
			released.append((h.name, m(h.amount)))
	rel_total = m(sum(a for _n, a in released))
	net = m(gross - rec_total - fee - tax - retention + rel_total)
	unreal = m(sum(m(x.amount) for x in lines if x.unrealised))
	st = Statement(gross, applied, carried, fee, taxable, tax, retention, released, net, unreal, expired)
	st.tax_note, st.tax_rate = tax_note, tax_rate
	return st


# =========================================================================== tax rules (WHT / TDS ...)

PERIODS = ("None", "Per payment", "Monthly", "Quarterly", "Financial year", "Calendar year")


@dataclass
class TaxRule:
	name: str
	enabled: bool = True
	resident_pct: float = 0
	nonresident_pct: float = 0
	no_pin_pct: float = 0  # higher rate when the doctor has no tax PIN / PAN (0 = same as normal)
	threshold: float = 0
	threshold_period: str = "None"
	threshold_basis: str = "Whole amount once crossed"  # | "Excess over threshold"
	threshold_residents_only: bool = True
	fy_start_month: int = 1
	remittance_day: int = 20  # due on this day of the month after the period
	remittance_period: str = "Monthly"  # Monthly | Quarterly
	skip_employees: bool = True  # employees are taxed through payroll


def _add_months(d: date, n: int) -> date:
	y, mth = divmod(d.month - 1 + n, 12)
	return date(d.year + y, mth + 1, 1)


def period_bounds(on: date, period: str, fy_start_month: int = 1) -> Tuple[date, date]:
	"""Start and end (inclusive) of the threshold period containing ``on``."""
	if period in ("Per payment", "None"):
		return on, on
	if period == "Monthly":
		start = date(on.year, on.month, 1)
		return start, _add_months(start, 1) - timedelta(days=1)
	if period == "Calendar year":
		return date(on.year, 1, 1), date(on.year, 12, 31)
	fy = max(1, min(12, int(fy_start_month or 1)))
	start_year = on.year if on.month >= fy else on.year - 1
	fy_start = date(start_year, fy, 1)
	if period == "Financial year":
		return fy_start, _add_months(fy_start, 12) - timedelta(days=1)
	if period == "Quarterly":
		q = ((on.year - fy_start.year) * 12 + on.month - fy_start.month) // 3
		start = _add_months(fy_start, 3 * q)
		return start, _add_months(start, 3) - timedelta(days=1)
	raise RuleStop(f"Unknown tax period {period}")


def remittance_due(paid_on: date, rule: TaxRule) -> date:
	"""Day the withheld tax must reach the tax authority."""
	if rule.remittance_period == "Quarterly":
		_s, end = period_bounds(paid_on, "Quarterly", rule.fy_start_month)
		base = _add_months(date(end.year, end.month, 1), 1)
	else:
		base = _add_months(date(paid_on.year, paid_on.month, 1), 1)
	day = max(1, min(28, int(rule.remittance_day or 1)))
	return date(base.year, base.month, day)


@dataclass
class TaxResult:
	tax: Decimal
	rate: float
	note: str
	period_start: date
	period_end: date


def compute_tax(rule: Optional[TaxRule], taxable, on: date, *, resident: bool = True, has_pin: bool = True, employee: bool = False,
	period_taxable_before=0, period_tax_before=0, lower_rate: Optional[float] = None) -> TaxResult:
	"""Tax on this payout, knowing what was already paid and withheld in the threshold period.

	Kenya WHT: 5% resident above KSh 24,000 a month (whole amount), 20% non-resident.
	India TDS 194J: 10% once payments in the financial year exceed the threshold (whole amount, with catch-up),
	higher rate without PAN.
	"""
	taxable = m(taxable)
	if not rule or not rule.enabled:
		return TaxResult(m(0), 0, "tax switched off", on, on)
	start, end = period_bounds(on, rule.threshold_period, rule.fy_start_month)
	if employee and rule.skip_employees:
		return TaxResult(m(0), 0, "employee: taxed through payroll", start, end)
	rate = rule.resident_pct if resident else rule.nonresident_pct
	if not has_pin and rule.no_pin_pct:
		rate = max(rate, rule.no_pin_pct)
	if lower_rate is not None and has_pin:
		rate = lower_rate
	r = Decimal(str(rate)) / 100
	thr = m(rule.threshold)
	uses_threshold = rule.threshold_period not in ("None",) and thr > 0 and (resident or not rule.threshold_residents_only)
	if not uses_threshold:
		return TaxResult(m(taxable * r), rate, "", start, end)
	if rule.threshold_period == "Per payment":
		return TaxResult(m(taxable * r) if taxable > thr else m(0), rate, "" if taxable > thr else "below the per-payment threshold", start, end)
	cum = m(period_taxable_before) + taxable
	if cum <= thr:
		return TaxResult(m(0), rate, f"below the {rule.threshold_period.lower()} threshold so far", start, end)
	due = cum * r if rule.threshold_basis == "Whole amount once crossed" else (cum - thr) * r
	tax = max(m(0), m(due) - m(period_tax_before))
	note = "threshold crossed: tax on the whole period's amount (includes earlier payments)" if m(period_taxable_before) and rule.threshold_basis == "Whole amount once crossed" and not m(period_tax_before) else ""
	return TaxResult(tax, rate, note, start, end)
