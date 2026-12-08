"""Medical record access decisions.

Policy evaluated in this order; the first rule that decides wins:

 1. Super users (Administrator / System Manager when allowed by settings) ......... allow
 2. Record belongs to a company the user is not authorised for ................. deny*
 3. User is a Record Authority (Medical Records Officer) for the record company . allow
 4. User holds an active access grant for the patient (approved or break-glass) . allow
 5. User authored the record / is the treating practitioner on it .............. allow
 6. Record is *restricted* (VIP, HIV, mental health, staff patient ...) .......... deny
 7. Active care relationship (open visit/appointment with this user) ............ allow
 8. Same department as the record (if policy allows) ........................... allow
 9. A Specialty Sharing Group links the user's and the record's departments
    for this document type in this company ..................................... allow
10. Otherwise ................................................................. deny

* a grant whose ``cross_company`` flag is set can still open it (rule 4 is
  checked first for that case).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, List, Optional, Set


@dataclass
class Grant:
	patient: str
	valid_from: datetime
	valid_till: datetime
	company: Optional[str] = None  # None = any company the user belongs to
	cross_company: bool = False
	doctypes: Set[str] = field(default_factory=set)  # empty = all
	grant_type: str = "Standard"  # Standard | Emergency (break-glass)

	def active(self, now: datetime) -> bool:
		return self.valid_from <= now <= self.valid_till


@dataclass
class SharingGroup:
	name: str
	departments: Set[str]
	doctypes: Set[str] = field(default_factory=set)  # empty = all protected doctypes
	companies: Set[str] = field(default_factory=set)  # empty = all companies
	include_restricted: bool = False
	enabled: bool = True
	visit_types: Set[str] = field(default_factory=set)  # OP | IP | Daycare | ER; empty = all


@dataclass
class UserContext:
	user: str
	roles: Set[str]
	companies: Set[str]
	departments: Set[str] = field(default_factory=set)
	practitioner: Optional[str] = None
	authority_companies: Set[str] = field(default_factory=set)
	grants: List[Grant] = field(default_factory=list)
	care_patients: Set[str] = field(default_factory=set)  # patients with active care relationship


@dataclass
class RecordContext:
	doctype: str
	patient: Optional[str]
	company: Optional[str]
	department: Optional[str] = None
	practitioner: Optional[str] = None
	owner: Optional[str] = None
	restricted: bool = False
	visit_type: Optional[str] = None  # OP | IP | Daycare | ER


@dataclass
class Policy:
	enforce: bool = True
	superuser_roles: Set[str] = field(default_factory=lambda: {"System Manager"})
	allow_same_department: bool = True
	sharing_groups: List[SharingGroup] = field(default_factory=list)
	unrestricted_roles: Set[str] = field(default_factory=set)  # e.g. billing roles for non-clinical doctypes


@dataclass
class Decision:
	allowed: bool
	rule: str
	reason: str = ""
	via_grant: Optional[Grant] = None

	def __bool__(self):
		return self.allowed


def _grant_for(user: UserContext, rec: RecordContext, now: datetime) -> Optional[Grant]:
	for g in user.grants:
		if g.patient != rec.patient or not g.active(now):
			continue
		if g.doctypes and rec.doctype not in g.doctypes:
			continue
		if rec.company and not g.cross_company:
			if g.company and g.company != rec.company:
				continue
			if rec.company not in user.companies:
				continue
		return g
	return None


def decide(user: UserContext, rec: RecordContext, policy: Policy, now: datetime) -> Decision:
	if not policy.enforce:
		return Decision(True, "disabled", "Access control is disabled")

	if user.user == "Administrator" or (user.roles & policy.superuser_roles):
		return Decision(True, "superuser")

	if user.roles & policy.unrestricted_roles:
		return Decision(True, "unrestricted_role")

	grant = _grant_for(user, rec, now) if rec.patient else None

	if rec.company and rec.company not in user.companies:
		if grant and grant.cross_company:
			return Decision(True, "grant", f"{grant.grant_type} cross-company grant", grant)
		return Decision(False, "company", f"Not authorised for company {rec.company}")

	if rec.company and rec.company in user.authority_companies:
		return Decision(True, "authority")

	if grant:
		return Decision(True, "grant", f"{grant.grant_type} grant", grant)

	if (user.practitioner and rec.practitioner == user.practitioner) or (rec.owner and rec.owner == user.user):
		return Decision(True, "author")

	if rec.restricted:
		restricted_groups = [
			g for g in _matching_groups(user, rec, policy.sharing_groups) if g.include_restricted
		]
		if restricted_groups:
			return Decision(True, "sharing_group", f"Restricted record shared via {restricted_groups[0].name}")
		return Decision(False, "restricted", "Restricted record: request access from the Record Authority")

	if rec.patient and rec.patient in user.care_patients:
		return Decision(True, "care_relationship")

	if policy.allow_same_department and rec.department and rec.department in user.departments:
		return Decision(True, "department")

	groups = _matching_groups(user, rec, policy.sharing_groups)
	if groups:
		return Decision(True, "sharing_group", f"Shared via {groups[0].name}")

	return Decision(False, "no_relationship", "No care relationship with this patient")


def _matching_groups(user: UserContext, rec: RecordContext, groups: Iterable[SharingGroup]) -> List[SharingGroup]:
	if not rec.department or not user.departments:
		return []
	out = []
	for g in groups:
		if not g.enabled:
			continue
		if g.companies and rec.company not in g.companies:
			continue
		if g.doctypes and rec.doctype not in g.doctypes:
			continue
		if rec.visit_type and g.visit_types and rec.visit_type not in g.visit_types:
			continue
		if rec.department in g.departments and (user.departments & g.departments):
			out.append(g)
	return out


def visible_departments(user: UserContext, policy: Policy, doctype: str, company: Optional[str] = None) -> Set[str]:
	"""Departments whose (non-restricted) records the user may list — used to build
	list-view query conditions."""
	depts = set(user.departments) if policy.allow_same_department else set()
	for g in policy.sharing_groups:
		if not g.enabled or (g.doctypes and doctype not in g.doctypes):
			continue
		if company and g.companies and company not in g.companies:
			continue
		if user.departments & g.departments:
			depts |= g.departments
	return depts
