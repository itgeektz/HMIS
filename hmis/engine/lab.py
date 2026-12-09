"""Laboratory rules, free of Frappe so they can be unit-tested.

Three records, three number series (spec rev 3, section 3.1):

* the bill (billing series) only shows a summary built from its tests;
* the sample (sample series, LAB-005): one tube, grouped by patient + visit + order + specimen + container;
* the lab test (Lab Test Number series, LAB-022): one per test, with its own status.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


class LabRuleError(Exception):
	"""A lab rule refused the action; the message is shown to the user."""


# --------------------------------------------------------------------------- sample numbers (LAB-005)


@dataclass
class NumberFormat:
	mode: str = "Default"  # Default | Custom
	include_branch: bool = True
	date_format: str = "YYYYMMDD"  # YYYYMMDD | YYMMDD | DDMMYY | None
	letter: str = "S"
	seq_len: int = 5


DATE_FORMATS = {"YYYYMMDD": "%Y%m%d", "YYMMDD": "%y%m%d", "DDMMYY": "%d%m%y", "None": ""}


def effective_format(fmt: NumberFormat) -> NumberFormat:
	if fmt.mode == "Default":
		return NumberFormat("Default", True, "YYYYMMDD", "S", 5)
	return fmt


def number_prefix(fmt: NumberFormat, branch_code: str, on: date) -> str:
	"""Everything before the sequence; also the key of the daily per-branch counter."""
	f = effective_format(fmt)
	if f.include_branch and not (branch_code or "").strip():
		raise LabRuleError("No branch code: set it on the company or the collection point")
	parts = [(branch_code or "").strip().upper() if f.include_branch else ""]
	pattern = DATE_FORMATS.get(f.date_format or "None")
	if pattern is None:
		raise LabRuleError(f"Unknown date format {f.date_format}")
	parts.append(on.strftime(pattern) if pattern else "")
	parts.append((f.letter or "").strip().upper())
	return "".join(parts)


def format_number(prefix: str, seq: int, fmt: NumberFormat) -> str:
	f = effective_format(fmt)
	n = max(1, int(f.seq_len or 5))
	if seq >= 10**n:
		raise LabRuleError(f"The daily sample counter for {prefix} is full ({10**n - 1})")
	return f"{prefix}{seq:0{n}d}"


def number_length(fmt: NumberFormat, branch_code: str) -> int:
	return len(number_prefix(fmt, branch_code or "XXX", date(2026, 12, 31))) + max(1, int(effective_format(fmt).seq_len or 5))


def check_analysers(fmt: NumberFormat, branch_code: str, analysers: Iterable[Tuple[str, int, bool]]) -> None:
	"""analysers: (name, max sample-id length (0 = unknown), digits only). Refuse a format they cannot read."""
	length = number_length(fmt, branch_code)
	sample = format_number(number_prefix(fmt, branch_code or "XXX", date(2026, 12, 31)), 1, fmt)
	bad = []
	for name, max_len, digits_only in analysers:
		if max_len and length > max_len:
			bad.append(f"{name} reads at most {max_len} characters (format gives {length})")
		elif digits_only and not sample.isdigit():
			bad.append(f"{name} reads digits only (format gives {sample})")
	if bad:
		raise LabRuleError("Sample number format does not fit: " + "; ".join(bad))


# --------------------------------------------------------------------------- grouping (LAB-005)


@dataclass
class Request:
	"""One ordered test waiting for a sample."""

	name: str
	patient: str
	visit: str  # visit / admission / encounter: whatever identifies the episode
	order: str  # encounter or bill or IPD order
	test: str
	specimen: Optional[str]
	container: Optional[str]
	sample: Optional[str] = None  # current sample, if any
	status: str = "Awaiting Sample"


@dataclass
class OpenSample:
	name: str
	patient: str
	visit: str
	order: str
	specimen: str
	container: str
	status: str


SAMPLE_REUSABLE = ("Labelled", "Issued to Ward")  # a group can still join a sample that is not collected yet


def group_key(r: Request) -> Tuple[str, str, str, str, str]:
	return (r.patient, r.visit or "", r.order or "", r.specimen or "", r.container or "")


def plan_samples(requests: Sequence[Request], open_samples: Sequence[OpenSample] = ()) -> Tuple[Dict[tuple, Optional[str]], Dict[tuple, List[str]]]:
	"""Group requests; returns (key -> existing sample to reuse or None, key -> request names).

	A test without specimen or container never gets a number (no silent defaults)."""
	missing = [r.test for r in requests if not r.specimen or not r.container]
	if missing:
		raise LabRuleError("Specimen and container must be set in the test master for: " + ", ".join(sorted(set(missing))))
	busy = [r.test for r in requests if r.sample or r.status not in ("Awaiting Sample", "Awaiting Recollection")]
	if busy:
		raise LabRuleError("These tests already have a sample: " + ", ".join(sorted(set(busy))))
	groups: Dict[tuple, List[str]] = {}
	for r in requests:
		groups.setdefault(group_key(r), []).append(r.name)
	reuse: Dict[tuple, Optional[str]] = {}
	for key in groups:
		match = [s.name for s in open_samples if (s.patient, s.visit or "", s.order or "", s.specimen, s.container) == key and s.status in SAMPLE_REUSABLE]
		reuse[key] = match[0] if match else None
	return reuse, groups


# --------------------------------------------------------------------------- sample status (LAB-018..021)

SAMPLE_FLOW = {
	"Labelled": ("Issued to Ward", "Collected", "Cancelled"),
	"Issued to Ward": ("Collected", "Cancelled"),
	"Collected": ("Handed Over", "Dispatched", "Labelled", "Received", "Sent Out"),  # Labelled = De-Collect
	"Handed Over": ("Received", "Rejected", "Collected", "Sent Out"),
	"Dispatched": ("Received", "Rejected", "Sent Out"),
	"Received": (),
	"Rejected": (),
	"Sent Out": (),
	"Cancelled": (),
}
COLLECTION_DONE = ("Received", "Rejected", "Sent Out", "Cancelled")


def sample_move(current: str, new: str) -> str:
	if new not in SAMPLE_FLOW.get(current, ()):
		raise LabRuleError(f"A sample that is {current} cannot become {new}")
	return new


def can_decollect(status: str) -> bool:
	"""De-Collect only before the lab receives the sample (LAB-012)."""
	return status in ("Collected", "Handed Over", "Dispatched")


def check_patient_match(sample_patient: str, scanned_patient: str) -> None:
	"""Ward collection: wristband and tube label must match before Collected is saved (LAB-020)."""
	if not scanned_patient or scanned_patient != sample_patient:
		raise LabRuleError("Patient and tube label do not match. Check the wristband and the label.")


def handover_check(expected: Sequence[str], scanned: Sequence[str]) -> Tuple[List[str], List[str]]:
	"""Receiving a whole handover: (missing tubes, tubes not on the list)."""
	exp, sc = list(dict.fromkeys(expected)), list(dict.fromkeys(scanned))
	return [s for s in exp if s not in sc], [s for s in sc if s not in exp]


def is_overdue(since: Optional[datetime], minutes: int, now: datetime) -> bool:
	return bool(since and minutes and (now - since).total_seconds() > minutes * 60)


# --------------------------------------------------------------------------- dispatch (LAB-006)


def dispatch_default(master_outsourced: Sequence[bool]) -> bool:
	"""The Outsourced box is ticked only when every selected test is outsourced in the master."""
	return bool(master_outsourced) and all(master_outsourced)


def dispatch_route(outsourced_ticked: bool, master_outsourced: bool) -> Tuple[str, bool]:
	"""(route, manual override?) for one test."""
	route = "Outsourced" if outsourced_ticked else "In-house"
	return route, bool(outsourced_ticked) != bool(master_outsourced)


# --------------------------------------------------------------------------- lab test status (LAB-022, LAB-011, LAB-013)

RECEIVED, IN_RUN, ENTERED, VERIFIED_L1, VERIFIED_L2, RELEASED = "Received", "In Run", "Result Entered", "Verified L1", "Verified L2", "Released"
AMENDING = "Amending"
OUT_PENDING, OUT_SENT, OUT_RESULT = "Outsourced: Pending", "Outsourced: Sent", "Outsourced: Result Received"
CANCELLED = "Cancelled"
TEST_STATUSES = (RECEIVED, IN_RUN, ENTERED, VERIFIED_L1, VERIFIED_L2, RELEASED, AMENDING, OUT_PENDING, OUT_SENT, OUT_RESULT, CANCELLED)

ACTIONS = ("load", "save", "verify", "send_back", "release", "amend", "mark_outsourced", "cancel")


@dataclass
class TestState:
	name: str
	status: str
	verify_levels: int = 1  # 0, 1 or 2
	verified: int = 0  # levels done on the current version
	route: str = "In-house"
	result_mode: Optional[str] = None  # Entry | Upload (outsourced only)
	has_results: bool = False
	unsaved: bool = False  # the screen has changes not saved (LAB-009)
	open_amendment: bool = False
	skip_proceed: bool = False  # LAB-007 setting


def _entry_open(t: TestState) -> bool:
	if t.route == "Outsourced":
		return t.status in (OUT_SENT, OUT_RESULT, AMENDING)  # LAB-013: only once sent to a centre
	return t.status in (RECEIVED, IN_RUN, ENTERED, AMENDING) and (t.status != RECEIVED or t.skip_proceed)


def eligible(t: TestState, action: str) -> Optional[str]:
	"""None when the action applies to this test, else the reason it is skipped."""
	s = t.status
	if s == CANCELLED:
		return "cancelled"
	if action == "load":
		return None if (t.route == "In-house" and s == RECEIVED) else f"is {s}"
	if action == "save":
		return None if _entry_open(t) else ("not sent to a centre yet" if t.route == "Outsourced" else "load it to a run first" if s == RECEIVED else f"is {s}")
	if action == "verify":
		if t.unsaved:
			return "has unsaved result changes; save first"
		if not t.has_results:
			return "has no saved result"
		if t.verified >= t.verify_levels:
			return "needs no further verification"
		return None if s in (ENTERED, VERIFIED_L1, OUT_RESULT, AMENDING) else f"is {s}"
	if action == "send_back":
		return None if s in (ENTERED, VERIFIED_L1, VERIFIED_L2, OUT_RESULT) else f"is {s}"
	if action == "release":
		if t.unsaved:
			return "has unsaved result changes; save first"
		if not t.has_results:
			return "has no saved result"
		if t.verified < t.verify_levels:
			return f"needs verification level {t.verified + 1}"
		return None if s in (ENTERED, VERIFIED_L1, VERIFIED_L2, OUT_RESULT, AMENDING) else f"is {s}"
	if action == "amend":
		if t.open_amendment or s == AMENDING:
			return "already has an open amendment"
		return None if s == RELEASED else "is not released"
	if action == "mark_outsourced":
		return None if s == OUT_PENDING else f"is {s}"
	if action == "cancel":
		return None if (not t.has_results and s in (RECEIVED, IN_RUN, OUT_PENDING, OUT_SENT)) else "has a result; amend it instead"
	raise LabRuleError(f"Unknown action {action}")


def split_eligible(tests: Sequence[TestState], action: str) -> Tuple[List[str], Dict[str, str]]:
	"""Bulk actions stay test-wise: (eligible names, skipped name -> reason)."""
	ok, skipped = [], {}
	for t in tests:
		why = eligible(t, action)
		if why:
			skipped[t.name] = why
		else:
			ok.append(t.name)
	return ok, skipped


def status_after(t: TestState, action: str) -> Tuple[str, int]:
	"""(new status, verified levels) after an eligible action."""
	if action == "load":
		return IN_RUN, 0
	if action == "save":
		if t.status == AMENDING:
			return AMENDING, 0
		return (OUT_RESULT if t.route == "Outsourced" else ENTERED), 0  # a changed result needs verifying again
	if action == "verify":
		v = t.verified + 1
		if t.status == AMENDING:
			return AMENDING, v
		return (VERIFIED_L1 if v == 1 else VERIFIED_L2), v
	if action == "send_back":
		return (OUT_RESULT if t.route == "Outsourced" else ENTERED), 0
	if action == "release":
		return RELEASED, t.verified
	if action == "amend":
		return AMENDING, 0
	if action == "mark_outsourced":
		return OUT_SENT, 0
	if action == "cancel":
		return CANCELLED, 0
	raise LabRuleError(f"Unknown action {action}")


def result_mode(current: Optional[str], wanted: str) -> str:
	"""Outsourced test: typed results or an uploaded report, never both (LAB-013)."""
	if wanted not in ("Entry", "Upload"):
		raise LabRuleError("Result mode is Entry or Upload")
	if current and current != wanted:
		raise LabRuleError(f"This test already uses {current}; remove it first to use {wanted}")
	return wanted


MAX_UPLOAD_BYTES = 15 * 1024 * 1024
UPLOAD_TYPES = (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp")


def check_upload(filename: str, size: int) -> None:
	if not (filename or "").lower().endswith(UPLOAD_TYPES):
		raise LabRuleError("Upload a PDF or an image")
	if size > MAX_UPLOAD_BYTES:
		raise LabRuleError("The file is larger than 15 MB")


def amend_check(addendum: str) -> None:
	if not (addendum or "").strip():
		raise LabRuleError("An amendment needs an addendum: what changed and why")


def release_needs_cosign(version: int) -> bool:
	"""Release of an amended result needs a co-sign (LAB_AMEND_RELEASE_COSIGN)."""
	return version > 1


# --------------------------------------------------------------------------- summaries and printing


def summary(statuses: Sequence[str]) -> str:
	"""'3 tests: 1 released, 1 in run, 1 awaiting sample' for bills and orders."""
	if not statuses:
		return "No lab tests"
	order = ["Awaiting Sample", "Awaiting Recollection", "Labelled", "Issued to Ward", "Collected", "Handed Over", "Dispatched",
		RECEIVED, IN_RUN, ENTERED, VERIFIED_L1, VERIFIED_L2, AMENDING, OUT_PENDING, OUT_SENT, OUT_RESULT, RELEASED, CANCELLED]
	counts: Dict[str, int] = {}
	for s in statuses:
		counts[s] = counts.get(s, 0) + 1
	parts = [f"{counts[s]} {s.lower()}" for s in sorted(counts, key=lambda x: order.index(x) if x in order else 99)]
	n = len(statuses)
	return f"{n} test{'s' if n != 1 else ''}: " + ", ".join(parts)


@dataclass
class PrintItem:
	name: str
	status: str
	route: str = "In-house"
	result_mode: Optional[str] = None


def print_plan(selected: Sequence[PrintItem]) -> Tuple[List[str], List[str], List[str]]:
	"""(combined report tests, separate uploaded reports, skipped) - only selected, released tests (LAB-010/014/015)."""
	combined, separate, skipped = [], [], []
	for t in selected:
		if t.status != RELEASED and t.status != AMENDING:
			skipped.append(t.name)
		elif t.route == "Outsourced" and t.result_mode == "Upload":
			separate.append(t.name)
		else:
			combined.append(t.name)
	return combined, separate, skipped
