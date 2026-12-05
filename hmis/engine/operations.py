"""Operations rules (ERPNext): FEFO batch dispensing, insurance claim
remittance, reorder suggestions and department cost-center resolution."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Optional, Tuple

# --------------------------------------------------------------------------- dispensing (FEFO)


@dataclass
class BatchStock:
	batch_no: str
	qty: float
	expiry: Optional[date] = None


@dataclass
class Allocation:
	batch_no: Optional[str]
	qty: float
	expiry: Optional[date] = None


@dataclass
class DispensePlan:
	allocations: List[Allocation]
	shortfall: float
	skipped: List[Tuple[str, str]] = field(default_factory=list)  # (batch, reason)

	@property
	def allocated(self) -> float:
		return sum(a.qty for a in self.allocations)


def plan_fefo(required: float, batches: Iterable[BatchStock], today: date, min_shelf_days: int = 0) -> DispensePlan:
	"""First-expiry-first-out. Expired batches and batches expiring inside the
	minimum shelf life (enough to finish the course) are never dispensed."""
	need = float(required or 0)
	usable, skipped = [], []
	for b in batches:
		if b.qty <= 0:
			continue
		if b.expiry and b.expiry < today:
			skipped.append((b.batch_no, "expired"))
			continue
		if b.expiry and min_shelf_days and b.expiry < today + timedelta(days=min_shelf_days):
			skipped.append((b.batch_no, f"expires within {min_shelf_days} days"))
			continue
		usable.append(b)
	usable.sort(key=lambda b: (b.expiry or date.max, b.batch_no))
	allocs = []
	for b in usable:
		if need <= 1e-9:
			break
		take = min(need, b.qty)
		allocs.append(Allocation(b.batch_no, round(take, 6), b.expiry))
		need -= take
	return DispensePlan(allocs, round(max(need, 0), 6), skipped)


def plan_non_batch(required: float, available: float) -> DispensePlan:
	take = max(min(float(required or 0), float(available or 0)), 0)
	return DispensePlan([Allocation(None, take)] if take else [], round(float(required or 0) - take, 6))


# --------------------------------------------------------------------------- claims

WRITE_OFF, BILL_PATIENT, RESUBMIT = "Write Off", "Bill Patient", "Resubmit"


@dataclass
class ClaimLine:
	reference: str  # Sales Invoice
	claimed: float
	paid: float = 0
	rejected: float = 0
	rejection_reason: Optional[str] = None


@dataclass
class LineSettlement:
	reference: str
	claimed: Decimal
	paid: Decimal
	rejected: Decimal
	open: Decimal
	status: str  # Pending | Paid | Partly Paid | Rejected | Settled
	action: Optional[str] = None


def _m(v) -> Decimal:
	return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class ClaimError(ValueError):
	pass


def settle(lines: Iterable[ClaimLine], reason_actions: Dict[str, str], default_action: str = RESUBMIT) -> List[LineSettlement]:
	out = []
	for ln in lines:
		claimed, paid, rejected = _m(ln.claimed), _m(ln.paid), _m(ln.rejected)
		if paid < 0 or rejected < 0:
			raise ClaimError(f"{ln.reference}: negative amounts")
		if paid + rejected > claimed:
			raise ClaimError(f"{ln.reference}: paid {paid} + rejected {rejected} exceeds claimed {claimed}")
		open_amt = claimed - paid - rejected
		if paid == claimed:
			status = "Paid"
		elif rejected == claimed:
			status = "Rejected"
		elif open_amt == 0:
			status = "Settled"
		elif paid > 0 or rejected > 0:
			status = "Partly Paid"
		else:
			status = "Pending"
		action = None
		if rejected > 0:
			action = reason_actions.get(ln.rejection_reason or "", default_action)
		out.append(LineSettlement(ln.reference, claimed, paid, rejected, open_amt, status, action))
	return out


def batch_status(settlements: Iterable[LineSettlement], submitted: bool) -> str:
	s = list(settlements)
	if not submitted:
		return "Draft"
	if not s:
		return "Submitted"
	if all(x.open == 0 for x in s):
		return "Closed"
	if any(x.paid > 0 or x.rejected > 0 for x in s):
		return "Partly Settled"
	return "Submitted"


def distribute_lump_sum(amount: float, lines: Iterable[ClaimLine]) -> List[Decimal]:
	"""Payer remits one amount without line detail: allocate oldest first."""
	left = _m(amount)
	out = []
	for ln in lines:
		open_amt = _m(ln.claimed) - _m(ln.paid) - _m(ln.rejected)
		take = min(left, max(open_amt, Decimal("0")))
		out.append(take)
		left -= take
	if left > 0:
		raise ClaimError(f"Remittance exceeds open claims by {left}")
	return out


# --------------------------------------------------------------------------- reorder


@dataclass
class ReorderInput:
	item_code: str
	warehouse: str
	actual_qty: float
	on_order_qty: float = 0  # ordered + requested, not yet received
	consumed_qty: float = 0  # issued in the lookback window
	lookback_days: int = 30
	lead_time_days: int = 7
	safety_days: int = 7
	cover_days: int = 30  # how long the order should last after arrival
	min_order_qty: float = 0
	reorder_level: float = 0  # ERPNext Item Reorder level, if set
	reorder_qty: float = 0


@dataclass
class ReorderSuggestion:
	item_code: str
	warehouse: str
	qty: float
	reason: str
	daily_use: float = 0


def suggest_reorder(r: ReorderInput) -> Optional[ReorderSuggestion]:
	position = float(r.actual_qty) + float(r.on_order_qty)
	daily = float(r.consumed_qty) / max(int(r.lookback_days), 1)
	if r.reorder_level and position <= r.reorder_level:
		qty = max(float(r.reorder_qty or 0), float(r.reorder_level) * 2 - position)
		reason = f"At/below reorder level {r.reorder_level:g}"
	elif daily > 0:
		reorder_point = daily * (r.lead_time_days + r.safety_days)
		if position > reorder_point:
			return None
		target = daily * (r.lead_time_days + r.safety_days + r.cover_days)
		qty = target - position
		reason = f"Uses {daily:.2f}/day; stock covers {position / daily:.1f} days < {r.lead_time_days + r.safety_days}"
	else:
		return None
	if qty <= 0:
		return None
	moq = float(r.min_order_qty or 0)
	if moq > 0:
		qty = math.ceil(qty / moq) * moq
	else:
		qty = math.ceil(qty)
	return ReorderSuggestion(r.item_code, r.warehouse, float(qty), reason, round(daily, 3))


# --------------------------------------------------------------------------- accounting


def resolve_cost_center(
	department: Optional[str],
	department_map: Dict[str, str],
	service_unit_cost_center: Optional[str] = None,
	company_default: Optional[str] = None,
) -> Optional[str]:
	"""Department mapping > service unit > company default."""
	if department and department_map.get(department):
		return department_map[department]
	return service_unit_cost_center or company_default
