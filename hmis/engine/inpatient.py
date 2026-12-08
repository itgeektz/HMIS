"""Inpatient (IPD) rules: pure python, no Frappe imports.

Covers the bed state machine, room-charge days and automatic charges, the money
gate, approval routing, medication-chart slots and return balances, note
amendment rights, discharge authoring, clearance readiness, the gate-pass
checklist and the discharge-reversal window.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from hmis.engine.dha_rules import FREQUENCIES


class RuleStop(Exception):
	"""A rule refused the action; the message is for the user."""


def money(x) -> Decimal:
	return Decimal(str(x or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# =========================================================================== beds


@dataclass
class BedStatus:
	name: str
	occupied: bool = False
	bookable: bool = False
	next_allowed: Set[str] = field(default_factory=set)


DEFAULT_BED_STATUSES: List[Tuple[str, str, bool, bool, Tuple[str, ...]]] = [
	# name, colour, occupied, bookable, next allowed
	("Vacant Clean", "#1f8a5b", False, True, ("Reserved", "Blocked")),
	("Reserved", "#1d6fa5", False, False, ("Occupied", "Vacant Clean")),
	("Occupied", "#c0392b", True, False, ("Discharge Pending", "Vacated Dirty")),
	("Discharge Pending", "#b26a00", True, False, ("Occupied", "Vacated Dirty")),
	("Vacated Dirty", "#8e44ad", False, False, ("Housekeeping", "Vacant Clean")),
	("Housekeeping", "#16a085", False, False, ("Vacant Clean", "Blocked")),
	("Blocked", "#7f8c8d", False, False, ("Vacant Clean",)),
]


def check_bed_transition(statuses: Dict[str, BedStatus], current: Optional[str], new: str) -> None:
	if new not in statuses:
		raise RuleStop(f"Unknown bed status {new}")
	if not current or current == new:
		return
	cur = statuses.get(current)
	if cur and cur.next_allowed and new not in cur.next_allowed:
		raise RuleStop(f"A bed cannot go from {current} to {new}. Allowed: {', '.join(sorted(cur.next_allowed))}")


# =========================================================================== room charges


@dataclass
class Stay:
	room_type: str
	start: datetime
	end: Optional[datetime]  # None = still in this room


def charge_days(stays: Sequence[Stay], until: datetime, boundary: str = "Midnight", half_day_after: Optional[int] = 18,
	discharge_half_day_before: Optional[int] = None) -> Dict[str, float]:
	"""Days to charge per room type.

	Midnight: each calendar day counts once, for the room the patient was in at
	the *end* of that day (or at discharge on the last day). Admission after
	``half_day_after`` o'clock counts as half a day; with
	``discharge_half_day_before`` a discharge before that hour makes the last day half.
	24h: each started 24 hours from admission counts as one day, for the room
	occupied at the start of that block.
	"""
	if not stays:
		return {}
	stays = sorted(stays, key=lambda s: s.start)
	first, last_end = stays[0].start, min(until, stays[-1].end or until)
	out: Dict[str, float] = {}

	def room_at(t: datetime) -> str:
		cur = stays[0].room_type
		for s in stays:
			if s.start <= t:
				cur = s.room_type
		return cur

	if boundary == "24h":
		blocks = max(1, math.ceil((last_end - first).total_seconds() / 86400))
		for i in range(blocks):
			r = room_at(first + timedelta(days=i))
			out[r] = out.get(r, 0) + 1
		return out

	day = first.date()
	while day <= last_end.date():
		end_of_day = datetime.combine(day, time(23, 59, 59))
		t = min(end_of_day, last_end)
		r = room_at(t)
		units = 1.0
		if day == first.date() and half_day_after is not None and first.hour >= half_day_after:
			units = 0.5
		if day == last_end.date() and day != first.date() and discharge_half_day_before is not None and last_end.hour < discharge_half_day_before:
			units = 0.5
		out[r] = out.get(r, 0) + units
		day += timedelta(days=1)
	return out


@dataclass
class AutoCharge:
	item_code: str
	mode: str  # "Once per admission" | "Every day"
	qty: float = 1
	rate: Optional[float] = None
	skip_payer_kinds: Set[str] = field(default_factory=set)  # e.g. {"SHA"}: covered by per diem


def auto_charge_lines(policies: Dict[str, List[AutoCharge]], days: Dict[str, float], payer_kind: str,
	already: Dict[Tuple[str, str], float]) -> List[Tuple[str, str, float, Optional[float]]]:
	"""(room_type, item_code, qty_to_add, rate) still to post, given what is posted already."""
	out = []
	for room, n in days.items():
		for ac in policies.get(room, []):
			if payer_kind in ac.skip_payer_kinds:
				continue
			due = ac.qty if ac.mode == "Once per admission" else ac.qty * n
			if ac.mode == "Once per admission":
				# once per admission, whichever room it first applies to
				posted_any = sum(v for (r, i), v in already.items() if i == ac.item_code)
				todo = due - posted_any
			else:
				todo = due - already.get((room, ac.item_code), 0)
			if todo > 0:
				out.append((room, ac.item_code, round(todo, 4), ac.rate))
	return out


# =========================================================================== money gate


@dataclass
class Purse:
	"""What the patient (cash share) can still spend."""

	deposits: Decimal = Decimal(0)
	credit_limit: Decimal = Decimal(0)
	cash_billed: Decimal = Decimal(0)  # cash share of charges already posted
	warn_pct: float = 80

	@property
	def available(self) -> Decimal:
		return money(self.deposits) + money(self.credit_limit) - money(self.cash_billed)


@dataclass
class GateResult:
	released: bool
	state: str  # Released | Emergency Released | Waiting for Money | Waiting for Preauth
	reason: str = ""
	warn: Optional[str] = None


def money_gate(amount, payer_share, purse: Purse, *, emergency: bool = False, preauth_needed: bool = False,
	preauth_ok: bool = True, payer_within_limit: bool = True) -> GateResult:
	"""Release an order to its department only when someone can pay for it.

	``payer_share`` = what insurers/SHA will cover; the rest is the cash share.
	Emergency orders are always released (and flagged for billing).
	"""
	amount, payer_share = money(amount), money(payer_share)
	cash_share = max(Decimal(0), amount - payer_share)
	if emergency:
		return GateResult(True, "Emergency Released", "Emergency: released first, billing follows up")
	if preauth_needed and not preauth_ok:
		return GateResult(False, "Waiting for Preauth", "The payer needs an approved preauthorisation for this item")
	if payer_share and not payer_within_limit:
		return GateResult(False, "Waiting for Money", "The payer's credit limit would be exceeded")
	avail = purse.available
	if cash_share > avail:
		return GateResult(False, "Waiting for Money",
			f"Patient share {cash_share} is more than the advance and credit available ({max(avail, Decimal(0))})")
	warn = None
	cover = money(purse.deposits) + money(purse.credit_limit)
	if cover > 0:
		used = (money(purse.cash_billed) + cash_share) / cover * 100
		if used >= Decimal(str(purse.warn_pct)):
			warn = f"{used.quantize(Decimal('1'))}% of the advance and credit is used"
	return GateResult(True, "Released", "", warn)


def advance_due(rules: Sequence[dict], visit_type: str, room_type: Optional[str], payer_kind: str) -> Tuple[Decimal, Decimal]:
	"""(advance, default credit) from the most specific matching rule.

	A rule matches on visit_type and, when set, room_type and payer_kind; more
	fields set = more specific.
	"""
	best, score = None, -1
	for r in rules:
		if r.get("visit_type") != visit_type:
			continue
		if r.get("room_type") and r["room_type"] != room_type:
			continue
		if r.get("payer_kind") and r["payer_kind"] != payer_kind:
			continue
		s = bool(r.get("room_type")) + bool(r.get("payer_kind"))
		if s > score:
			best, score = r, s
	if not best:
		return Decimal(0), Decimal(0)
	return money(best.get("amount")), money(best.get("credit_limit"))


# =========================================================================== approvals


@dataclass
class ApproverRule:
	request_type: str  # Credit Limit | Discount | Refund | Split | Reversal
	min_amount: float
	max_amount: float  # 0 = no upper bound
	approvers: List[str]
	company: Optional[str] = None


def pick_approvers(rules: Sequence[ApproverRule], request_type: str, amount, requester: str, company: Optional[str] = None) -> List[str]:
	"""Designated approvers for this amount, never the requester (maker-checker)."""
	amt = float(amount or 0)
	for r in sorted(rules, key=lambda x: x.min_amount):
		if r.request_type != request_type or (r.company and company and r.company != company):
			continue
		if amt >= r.min_amount and (not r.max_amount or amt <= r.max_amount):
			people = [u for u in r.approvers if u != requester]
			if not people:
				raise RuleStop("The only designated approver is the requester; add another approver for this band")
			return people
	raise RuleStop(f"No approver is designated for a {request_type} of {amt:,.2f}")


def refund_needs_approval(amount, threshold) -> bool:
	"""threshold 0 = every refund needs approval."""
	return float(threshold or 0) == 0 or float(amount or 0) > float(threshold)


# =========================================================================== medication chart


def mar_slots(frequency: str, start: datetime, end: datetime, times: Optional[Dict[str, List[str]]] = None) -> List[datetime]:
	"""Scheduled dose times between start and end for a frequency code."""
	f = FREQUENCIES.get((frequency or "").upper())
	if not f:
		raise RuleStop(f"Unknown frequency {frequency}")
	if f.prn:
		return []
	if f.stat:
		return [start]
	default_times = {
		"OD": ["08:00"], "BD": ["08:00", "20:00"], "TID": ["08:00", "14:00", "20:00"],
		"QID": ["06:00", "12:00", "18:00", "22:00"], "NOCTE": ["21:00"],
	}
	clock = (times or {}).get(f.code) or default_times.get(f.code)
	out: List[datetime] = []
	if f.period_unit == "d" and f.period == 1 and clock:
		day = start.date()
		while day <= end.date():
			for c in clock:
				h, m = (int(x) for x in c.split(":"))
				t = datetime.combine(day, time(h, m))
				if start <= t <= end:
					out.append(t)
			day += timedelta(days=1)
		return out
	step = {"d": 1, "wk": 7, "mo": 30}[f.period_unit] * f.period / max(f.doses_per_period, 1)
	t = start
	while t <= end:
		out.append(t)
		t += timedelta(days=step)
	return out


def return_balance(issued: float, given: float, returned: float, written_off: float = 0) -> float:
	"""What the ward can still send back to pharmacy."""
	return max(0.0, round(float(issued) - float(given) - float(returned) - float(written_off), 4))


def needs_witness(is_high_alert: bool, is_controlled: bool) -> bool:
	return bool(is_high_alert or is_controlled)


# =========================================================================== notes


def can_edit_note(author: str, user: str, created: datetime, signed: bool, now: datetime, edit_hours: float) -> Tuple[bool, str]:
	if user != author:
		return False, "Only the author can change this note; add an addendum instead"
	if signed:
		return False, "The note is signed; add an addendum instead"
	if edit_hours and now - created > timedelta(hours=edit_hours):
		return False, f"Notes can be edited for {edit_hours:g} hours; add an addendum instead"
	return True, ""


# =========================================================================== discharge


CARE_ROLES = ("Admitting Doctor", "Primary Consultant", "Assistant Doctor", "Ward Doctor", "Referred Specialist")


def summary_rights(user_roles_on_case: Set[str], draft_roles: Set[str], sign_roles: Set[str]) -> Tuple[bool, bool]:
	"""(may draft, may sign) the discharge summary for this case."""
	return bool(user_roles_on_case & (draft_roles | sign_roles)), bool(user_roles_on_case & sign_roles)


@dataclass
class Clearance:
	name: str
	status: str  # Pending | Cleared | Waived
	mandatory: bool = True


def discharge_ready(clearances: Sequence[Clearance], summary_signed: bool) -> List[str]:
	"""What still blocks billing from locking the bill."""
	missing = [c.name for c in clearances if c.mandatory and c.status == "Pending"]
	if not summary_signed:
		missing.append("Discharge summary not signed")
	return missing


@dataclass
class GatePassFacts:
	balance_due: Decimal = Decimal(0)
	payer_approved: bool = True
	bill_locked: bool = False
	fit_or_ama: bool = False
	summary_signed: bool = False
	meds_received: bool = True
	refund_pending: bool = False
	wristband_removed: bool = False
	deceased: bool = False
	death_notification: bool = False


GATE_PASS_ITEMS = [
	("bill_locked", "Bill locked"),
	("payment", "Payment settled or approved by the payer"),
	("fit", "Clinically fit, or AMA form signed"),
	("summary", "Discharge summary signed"),
	("meds", "Discharge medicines received"),
	("refund", "Refund paid or acknowledged"),
	("wristband", "Wristband removed"),
]


def gate_pass_checklist(f: GatePassFacts, enabled: Optional[Iterable[str]] = None) -> List[Tuple[str, str, bool]]:
	ok = {
		"bill_locked": f.bill_locked,
		"payment": money(f.balance_due) <= 0 and f.payer_approved,
		"fit": f.fit_or_ama or f.deceased,
		"summary": f.summary_signed,
		"meds": f.meds_received or f.deceased,
		"refund": not f.refund_pending,
		"wristband": f.wristband_removed,
	}
	keys = set(enabled) if enabled else {k for k, _ in GATE_PASS_ITEMS}
	out = [(k, label, ok[k]) for k, label in GATE_PASS_ITEMS if k in keys]
	if f.deceased:
		out.append(("death", "Death notification issued", f.death_notification))
	return out


def can_reverse_discharge(gate_pass_used_at: Optional[datetime], now: datetime, window_hours: float, approver_ok: bool) -> Tuple[bool, str]:
	if not gate_pass_used_at:
		return True, ""
	if now - gate_pass_used_at > timedelta(hours=window_hours):
		return False, f"The patient left more than {window_hours:g} hours ago; readmit instead"
	if not approver_ok:
		return False, "After the gate pass, a reversal needs the designated approver"
	return True, ""


# =========================================================================== emergency


def unknown_patient_name(sex: Optional[str], approx_age: Optional[int], seq: int) -> Tuple[str, str]:
	"""(first_name, last_name) for an unidentified patient, e.g. ('Unknown', 'Male ~30y 0007')."""
	s = (sex or "Unknown").split()[0]
	age = f" ~{approx_age}y" if approx_age else ""
	return "Unknown", f"{s}{age} {seq:04d}"
