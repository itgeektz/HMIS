"""Workforce rules (HRMS): duty roster, leave/holiday availability, credentials,
and clinician fee sharing. Pure python; adapters in ``hmis.hr``."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Optional, Set

# --------------------------------------------------------------------------- roster


@dataclass
class Shift:
	start_date: date
	end_date: Optional[date]  # None = open-ended
	start_time: time
	end_time: time  # end <= start means the shift crosses midnight
	name: str = ""

	def covers(self, moment: datetime) -> bool:
		"""True if ``moment`` falls inside this shift on any assigned day,
		including the tail of an overnight shift that began the previous day."""
		for day in (moment.date(), moment.date() - timedelta(days=1)):
			if day < self.start_date or (self.end_date and day > self.end_date):
				continue
			begin = datetime.combine(day, self.start_time)
			end = datetime.combine(day, self.end_time)
			if end <= begin:
				end += timedelta(days=1)
			if begin <= moment < end:
				return True
		return False


@dataclass
class Leave:
	from_date: date
	to_date: date
	half_day_date: Optional[date] = None
	leave_type: str = ""
	name: str = ""

	def covers(self, d: date) -> bool:
		return self.from_date <= d <= self.to_date


@dataclass
class Availability:
	available: bool
	reason: str = ""
	code: str = "OK"  # OK | LEAVE | HOLIDAY | OFF_SHIFT


def availability(
	moment: datetime,
	shifts: Iterable[Shift] = (),
	leaves: Iterable[Leave] = (),
	holidays: Iterable[date] = (),
	require_shift: bool = False,
	half_day_cutoff: time = time(13, 0),
) -> Availability:
	d = moment.date()
	for lv in leaves:
		if lv.covers(d):
			if lv.half_day_date == d:
				# half day: morning off by convention, afternoon available
				if moment.time() < half_day_cutoff:
					return Availability(False, f"On half-day leave ({lv.leave_type}) until {half_day_cutoff:%H:%M}", "LEAVE")
				continue
			return Availability(False, f"On leave ({lv.leave_type}) {lv.from_date} to {lv.to_date}", "LEAVE")
	shifts = list(shifts)
	on_shift = any(s.covers(moment) for s in shifts)
	if d in set(holidays) and not on_shift:
		return Availability(False, f"Holiday on {d}", "HOLIDAY")
	if require_shift and not on_shift:
		return Availability(False, f"No shift assigned at {moment:%Y-%m-%d %H:%M}", "OFF_SHIFT")
	return Availability(True)


def affected_dates(leave: Leave) -> List[date]:
	out, d = [], leave.from_date
	while d <= leave.to_date:
		out.append(d)
		d += timedelta(days=1)
	return out


# --------------------------------------------------------------------------- credentials

VALID, EXPIRING, EXPIRED, MISSING, GRACE = "Valid", "Expiring", "Expired", "Missing", "Grace"


@dataclass
class CredentialType:
	name: str
	staff_types: Set[str] = field(default_factory=set)  # empty = all clinical staff
	blocks: Set[str] = field(default_factory=set)  # Prescribing | Record Access | Appointments
	warn_days: int = 30
	grace_days: int = 0
	mandatory: bool = True


@dataclass
class Credential:
	credential_type: str
	valid_till: Optional[date]
	valid_from: Optional[date] = None
	verified: bool = True
	number: str = ""


@dataclass
class CredentialStatus:
	credential_type: str
	status: str
	days_left: Optional[int]
	blocks: Set[str]
	message: str


def credential_status(types: Iterable[CredentialType], creds: Iterable[Credential], staff_type: str, today: date) -> List[CredentialStatus]:
	by_type: Dict[str, List[Credential]] = {}
	for c in creds:
		by_type.setdefault(c.credential_type, []).append(c)
	out = []
	for t in types:
		if t.staff_types and staff_type not in t.staff_types:
			continue
		have = [c for c in by_type.get(t.name, []) if c.verified and (not c.valid_from or c.valid_from <= today)]
		if not have:
			if t.mandatory:
				out.append(CredentialStatus(t.name, MISSING, None, set(t.blocks), f"{t.name} not on file"))
			continue
		best = max(have, key=lambda c: c.valid_till or date.max)
		if best.valid_till is None:
			out.append(CredentialStatus(t.name, VALID, None, set(), f"{t.name} valid (no expiry)"))
			continue
		days = (best.valid_till - today).days
		if days < 0:
			if -days <= t.grace_days:
				out.append(CredentialStatus(t.name, GRACE, days, set(), f"{t.name} expired {-days} day(s) ago; grace period ends in {t.grace_days + days} day(s)"))
			else:
				out.append(CredentialStatus(t.name, EXPIRED, days, set(t.blocks), f"{t.name} expired on {best.valid_till}"))
		elif days <= t.warn_days:
			out.append(CredentialStatus(t.name, EXPIRING, days, set(), f"{t.name} expires in {days} day(s)"))
		else:
			out.append(CredentialStatus(t.name, VALID, days, set(), f"{t.name} valid until {best.valid_till}"))
	return out


def blocked_actions(statuses: Iterable[CredentialStatus]) -> Set[str]:
	out: Set[str] = set()
	for s in statuses:
		out |= s.blocks
	return out


# --------------------------------------------------------------------------- fee sharing

BILLED, COLLECTED = "Billed", "Collected"


@dataclass
class FeeRule:
	name: str
	applies_to_type: str = "All"  # All | Order Type | Item Group | Item
	applies_to: str = ""
	practitioner: Optional[str] = None  # None = every practitioner
	department: Optional[str] = None
	share_pct: float = 0
	fixed_amount: float = 0  # per unit
	basis: str = BILLED
	priority: int = 0

	def specificity(self) -> tuple:
		t = {"Item": 3, "Item Group": 2, "Order Type": 1, "All": 0}.get(self.applies_to_type, 0)
		return (self.priority, 1 if self.practitioner else 0, t, 1 if self.department else 0)


@dataclass
class FeeLine:
	item_code: str
	qty: float
	amount: float  # net amount of the invoice line
	practitioner: str
	department: Optional[str] = None
	item_group: Optional[str] = None
	kind: Optional[str] = None
	reference: Optional[str] = None


@dataclass
class FeeShare:
	practitioner: str
	item_code: str
	base_amount: Decimal
	share_amount: Decimal
	rule: str
	basis: str
	reference: Optional[str] = None


def _money(v) -> Decimal:
	return Decimal(str(v or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def match_fee_rule(rules: Iterable[FeeRule], line: FeeLine) -> Optional[FeeRule]:
	cands = []
	for r in rules:
		if r.practitioner and r.practitioner != line.practitioner:
			continue
		if r.department and r.department != line.department:
			continue
		if r.applies_to_type == "Item" and r.applies_to != line.item_code:
			continue
		if r.applies_to_type == "Item Group" and r.applies_to != line.item_group:
			continue
		if r.applies_to_type == "Order Type" and r.applies_to != line.kind:
			continue
		cands.append(r)
	return max(cands, key=lambda r: r.specificity()) if cands else None


def compute_fee_shares(rules: Iterable[FeeRule], lines: Iterable[FeeLine]) -> List[FeeShare]:
	rules = list(rules)
	out = []
	for line in lines:
		if not line.practitioner:
			continue
		r = match_fee_rule(rules, line)
		if not r:
			continue
		base = _money(line.amount)
		share = _money(base * Decimal(str(r.share_pct)) / 100) + _money(Decimal(str(r.fixed_amount)) * Decimal(str(line.qty)))
		# never more than the line itself; credit notes (negative lines) reverse the share
		share = min(share, base) if base >= 0 else max(share, base)
		if share == 0:
			continue
		out.append(FeeShare(line.practitioner, line.item_code, base, share, r.name, r.basis, line.reference))
	return out


def payable(basis: str, invoice_outstanding: float) -> bool:
	"""Billed shares are payable at invoice submit; collected shares once fully paid."""
	return basis == BILLED or float(invoice_outstanding or 0) <= 0.005
