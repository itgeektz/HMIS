"""Unlimited multi-payer bill split (Kenya).

Order: at most one SHA payer, always first (paid at tariff, never above it);
then any number of private insurers / corporates in the order staff set on
the visit; the patient (cash) always last and takes whatever is left.

Per payer and line:
* SHA: pays min(tariff x qty, remaining) minus the co-pay DHA returns.
  The hospital price above tariff flows to the next payer.
* Insurer / corporate: pays coverage % of what reaches it, less its own
  co-pay, capped by remaining credit; whether it also pays co-pays left by
  earlier payers is a per-scheme setting (contracts differ).
* Cash: the rest.
Totals are conserved to the cent; every allocation carries a reason.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, List, Optional, Sequence

SHA, INSURER, CORPORATE, CASH = "SHA", "INSURER", "CORPORATE", "CASH"
D0 = Decimal("0")


def m(v) -> Decimal:
	return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class PayerSetupError(ValueError):
	pass


@dataclass
class LineTerms:
	covered: bool = True
	coverage_pct: float = 100
	copay_amount: float = 0  # fixed per line
	copay_pct: float = 0
	tariff_unit: Optional[float] = None  # SHA tariff per unit
	sha_copay: float = 0  # co-pay DHA returns for this line
	preauth_ok: bool = True  # preauth requirement satisfied (or not required)
	excluded_reason: str = ""


@dataclass
class Payer:
	key: str
	kind: str  # SHA | INSURER | CORPORATE | CASH
	name: str
	credit_limit: Optional[float] = None  # None = unlimited
	credit_used: float = 0
	alert_threshold_pct: float = 80
	covers_prior_copay: bool = False
	terms: Dict[str, LineTerms] = field(default_factory=dict)  # by line key; missing = default_terms
	default_terms: Optional[LineTerms] = None

	def terms_for(self, key: str) -> Optional[LineTerms]:
		return self.terms.get(key) or self.default_terms


@dataclass
class BillLine:
	key: str
	item_code: str
	qty: float
	unit_price: float

	@property
	def amount(self) -> Decimal:
		return m(Decimal(str(self.qty)) * Decimal(str(self.unit_price)))


@dataclass
class Allocation:
	line: str
	payer: str
	amount: Decimal
	reason: str


@dataclass
class SplitOutcome:
	allocations: List[Allocation]
	alerts: List[str]
	credit_used: Dict[str, Decimal]

	def total_for(self, payer: str) -> Decimal:
		return sum((a.amount for a in self.allocations if a.payer == payer), D0)

	def by_line(self, line: str) -> List[Allocation]:
		return [a for a in self.allocations if a.line == line]


def validate_payers(payers: Sequence[Payer]) -> None:
	shas = [i for i, p in enumerate(payers) if p.kind == SHA]
	if len(shas) > 1:
		raise PayerSetupError("Only one SHA payer per visit")
	if shas and shas[0] != 0:
		raise PayerSetupError("SHA must be the first payer")
	cash = [i for i, p in enumerate(payers) if p.kind == CASH]
	if len(cash) > 1:
		raise PayerSetupError("Only one cash (patient) payer")
	if cash and cash[0] != len(payers) - 1:
		raise PayerSetupError("Cash must be the last payer")
	keys = [p.key for p in payers]
	if len(set(keys)) != len(keys):
		raise PayerSetupError("Duplicate payer on the visit")


def split(lines: Sequence[BillLine], payers: Sequence[Payer]) -> SplitOutcome:
	validate_payers(payers)
	chain = list(payers)
	if not chain or chain[-1].kind != CASH:
		chain.append(Payer("cash", CASH, "Patient"))
	used = {p.key: m(p.credit_used) for p in chain}
	allocs: List[Allocation] = []
	alerts: List[str] = []
	alerted = set()

	for ln in lines:
		remaining = ln.amount
		copay_carry = D0  # co-pays left by earlier payers on this line
		for p in chain:
			if remaining <= 0:
				break
			if p.kind == CASH:
				allocs.append(Allocation(ln.key, p.key, remaining, "Patient balance"))
				remaining = D0
				break
			t = p.terms_for(ln.key)
			if t is None or not t.covered:
				continue
			if not t.preauth_ok:
				alerts.append(f"{p.name}: {ln.item_code} needs preauth; passed to next payer")
				continue
			if p.kind == SHA:
				cap = remaining if t.tariff_unit is None else min(remaining, m(Decimal(str(t.tariff_unit)) * Decimal(str(ln.qty))))
				copay = min(m(t.sha_copay), cap)
				pay = cap - copay
				copay_carry += copay
				reason = "SHA tariff" + (f" (co-pay {copay})" if copay else "")
			else:
				eligible = remaining if p.covers_prior_copay else max(remaining - copay_carry, D0)
				pay = m(eligible * Decimal(str(t.coverage_pct)) / 100)
				own_copay = min(m(t.copay_amount) + m(pay * Decimal(str(t.copay_pct)) / 100), pay)
				pay -= own_copay
				copay_carry = (copay_carry if not p.covers_prior_copay else D0) + own_copay
				reason = f"{p.name} {t.coverage_pct:g}%" + (f" (co-pay {own_copay})" if own_copay else "")
				if p.credit_limit is not None:
					available = max(m(p.credit_limit) - used[p.key], D0)
					if pay > available:
						alerts.append(f"{p.name}: credit limit reached; {pay - available} moves to next payer")
						pay = available
			if pay > 0:
				allocs.append(Allocation(ln.key, p.key, pay, reason))
				used[p.key] += pay
				remaining -= pay
				if p.credit_limit and p.key not in alerted and used[p.key] >= m(p.credit_limit) * Decimal(str(p.alert_threshold_pct)) / 100:
					alerts.append(f"{p.name}: {float(used[p.key] / m(p.credit_limit) * 100):.0f}% of credit limit used")
					alerted.add(p.key)
		if remaining > 0:  # chain ended without cash (defensive)
			allocs.append(Allocation(ln.key, "cash", remaining, "Patient balance"))
	return SplitOutcome(allocs, alerts, used)


# --------------------------------------------------------------------------- credit limits


@dataclass
class CreditRequest:
	payer: str
	requested_increase: float
	approved_increase: float = 0
	status: str = "Requested"  # Requested | Approved | Rejected
	fallback: str = ""  # Cash Advance | Cash Limit Increase
	remarks: str = ""


def apply_credit_decision(limit: float, req: CreditRequest) -> float:
	if req.status == "Approved":
		if req.approved_increase <= 0:
			raise PayerSetupError("Approved increase must be positive")
		return float(limit) + float(req.approved_increase)
	if req.status == "Rejected" and not req.remarks:
		raise PayerSetupError("Rejected credit increase needs remarks (and a cash fallback if any)")
	return float(limit)
