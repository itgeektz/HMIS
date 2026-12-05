"""Payer split at billing.

Takes priced lines plus the payer decision from ``order_checks`` and produces
two invoice bodies: one for the payer (insurer / corporate) and one for the
patient. Corrects the payer automatically: anything the plan does not cover,
co-pays, quantities over the plan limit, missing pre-authorisation (when
configured) and amounts above the remaining benefit limit move to the patient.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Iterable, List, Optional

from .order_checks import INSURANCE, PATIENT, SPLIT

D0 = Decimal("0")


def money(v) -> Decimal:
	return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass
class BillLine:
	item_code: str
	qty: float
	rate: float
	payer: str  # Insurance | Patient | Split
	coverage_pct: float = 0
	copay_amount: float = 0
	max_qty: float = 0
	preauth_required: bool = False
	preauth_number: Optional[str] = None
	reference: Optional[str] = None  # source row, for traceability

	@property
	def amount(self) -> Decimal:
		return money(Decimal(str(self.qty)) * Decimal(str(self.rate)))


@dataclass
class InvoiceLine:
	item_code: str
	qty: float
	rate: Decimal
	amount: Decimal
	reason: str = ""
	reference: Optional[str] = None


@dataclass
class SplitResult:
	payer_lines: List[InvoiceLine] = field(default_factory=list)
	patient_lines: List[InvoiceLine] = field(default_factory=list)

	@property
	def payer_total(self) -> Decimal:
		return sum((line.amount for line in self.payer_lines), D0)

	@property
	def patient_total(self) -> Decimal:
		return sum((line.amount for line in self.patient_lines), D0)


def _line(item, qty, amount, reason, ref) -> InvoiceLine:
	amount = money(amount)
	qty = float(qty) or 1.0
	rate = money(amount / Decimal(str(qty)))
	# keep amount exact; rate is informational when it cannot divide evenly
	return InvoiceLine(item, qty, rate, amount, reason, ref)


def split(
	lines: Iterable[BillLine],
	remaining_limit: Optional[float] = None,
	preauth_moves_to_patient: bool = False,
) -> SplitResult:
	out = SplitResult()
	limit = None if remaining_limit is None else money(remaining_limit)

	for bl in lines:
		total = bl.amount
		if bl.payer == PATIENT or bl.coverage_pct <= 0:
			out.patient_lines.append(_line(bl.item_code, bl.qty, total, "Not covered", bl.reference))
			continue
		if bl.preauth_required and not bl.preauth_number and preauth_moves_to_patient:
			out.patient_lines.append(_line(bl.item_code, bl.qty, total, "No pre-authorisation", bl.reference))
			continue

		covered_qty = float(bl.qty)
		if bl.max_qty and covered_qty > bl.max_qty:
			excess_qty = covered_qty - bl.max_qty
			covered_qty = bl.max_qty
			excess_amt = money(Decimal(str(excess_qty)) * Decimal(str(bl.rate)))
			out.patient_lines.append(_line(bl.item_code, excess_qty, excess_amt, "Above plan quantity", bl.reference))
		covered_amt = money(Decimal(str(covered_qty)) * Decimal(str(bl.rate)))

		pct = Decimal(str(min(max(bl.coverage_pct, 0), 100)))
		payer_amt = money(covered_amt * pct / 100)
		copay = min(money(bl.copay_amount), payer_amt)
		payer_amt -= copay

		if limit is not None:
			if payer_amt > limit:
				over = payer_amt - limit
				payer_amt = limit
				copay += over
				reason_limit = True
			else:
				reason_limit = False
			limit -= payer_amt
		else:
			reason_limit = False

		patient_amt = covered_amt - payer_amt
		if payer_amt > 0:
			out.payer_lines.append(_line(bl.item_code, covered_qty, payer_amt, "", bl.reference))
		if patient_amt > 0:
			reasons = []
			if pct < 100:
				reasons.append(f"Co-insurance {100 - pct:g}%")
			if bl.copay_amount:
				reasons.append("Co-pay")
			if reason_limit:
				reasons.append("Benefit limit exceeded")
			out.patient_lines.append(
				_line(bl.item_code, covered_qty, patient_amt, ", ".join(reasons) or "Patient share", bl.reference)
			)
	return out


def payer_for_invoice_line(line_payer: str) -> str:
	"""Map a line's payer decision to which invoice it may legitimately sit on."""
	return {INSURANCE: "payer", SPLIT: "both", PATIENT: "patient"}.get(line_payer, "patient")
