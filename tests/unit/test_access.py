from datetime import datetime, timedelta

from hmis.engine.access import (
	Grant,
	Policy,
	RecordContext,
	SharingGroup,
	UserContext,
	decide,
	visible_departments,
)

NOW = datetime(2026, 12, 5, 10, 0)
HQ, BR = "Hospital HQ", "Branch Clinic"


def doctor(**kw):
	base = dict(
		user="dr.a@h.org",
		roles={"Physician"},
		companies={HQ},
		departments={"Cardiology"},
		practitioner="HLC-PRAC-1",
	)
	base.update(kw)
	return UserContext(**base)


def rec(**kw):
	base = dict(doctype="Patient Encounter", patient="P-1", company=HQ, department="Orthopaedics")
	base.update(kw)
	return RecordContext(**base)


CARDIO_GROUP = SharingGroup("Cardio-Renal", {"Cardiology", "Nephrology"}, {"Patient Encounter", "Lab Test"})


def test_disabled_policy_allows():
	assert decide(doctor(), rec(), Policy(enforce=False), NOW).rule == "disabled"


def test_superuser_and_admin():
	assert decide(doctor(roles={"System Manager"}), rec(), Policy(), NOW).rule == "superuser"
	assert decide(doctor(user="Administrator", roles=set()), rec(), Policy(), NOW).allowed


def test_other_company_denied_even_same_department():
	d = decide(doctor(), rec(company=BR, department="Cardiology"), Policy(), NOW)
	assert not d.allowed and d.rule == "company"


def test_cross_company_grant():
	g = Grant("P-1", NOW - timedelta(hours=1), NOW + timedelta(hours=1), cross_company=True, grant_type="Emergency")
	d = decide(doctor(grants=[g]), rec(company=BR), Policy(), NOW)
	assert d.allowed and d.rule == "grant" and d.via_grant is g


def test_record_authority_for_company_only():
	u = doctor(authority_companies={HQ})
	assert decide(u, rec(restricted=True), Policy(), NOW).rule == "authority"
	assert not decide(u, rec(company=BR), Policy(), NOW).allowed


def test_grant_expiry_and_doctype_scope():
	g = Grant("P-1", NOW - timedelta(hours=3), NOW - timedelta(hours=1))
	assert not decide(doctor(grants=[g]), rec(), Policy(), NOW).allowed
	g2 = Grant("P-1", NOW - timedelta(hours=1), NOW + timedelta(hours=1), doctypes={"Lab Test"})
	assert not decide(doctor(grants=[g2]), rec(), Policy(), NOW).allowed
	assert decide(doctor(grants=[g2]), rec(doctype="Lab Test"), Policy(), NOW).allowed


def test_grant_for_other_patient_ignored():
	g = Grant("P-2", NOW - timedelta(hours=1), NOW + timedelta(hours=1))
	assert not decide(doctor(grants=[g]), rec(), Policy(), NOW).allowed


def test_author_can_read_own_restricted_record():
	assert decide(doctor(), rec(practitioner="HLC-PRAC-1", restricted=True), Policy(), NOW).rule == "author"
	assert decide(doctor(), rec(owner="dr.a@h.org", restricted=True), Policy(), NOW).allowed


def test_restricted_blocks_care_relationship_and_department():
	u = doctor(care_patients={"P-1"})
	d = decide(u, rec(department="Cardiology", restricted=True), Policy(), NOW)
	assert not d.allowed and d.rule == "restricted"


def test_restricted_shared_only_with_flagged_group():
	grp = SharingGroup("HIV clinic", {"Cardiology", "Orthopaedics"}, include_restricted=True)
	d = decide(doctor(), rec(restricted=True), Policy(sharing_groups=[grp]), NOW)
	assert d.allowed and d.rule == "sharing_group"


def test_care_relationship():
	assert decide(doctor(care_patients={"P-1"}), rec(), Policy(), NOW).rule == "care_relationship"


def test_same_department_configurable():
	r = rec(department="Cardiology")
	assert decide(doctor(), r, Policy(), NOW).rule == "department"
	assert not decide(doctor(), r, Policy(allow_same_department=False), NOW).allowed


def test_sharing_group_department_doctype_company():
	p = Policy(sharing_groups=[CARDIO_GROUP])
	assert decide(doctor(), rec(department="Nephrology"), p, NOW).rule == "sharing_group"
	assert not decide(doctor(), rec(department="Nephrology", doctype="Vital Signs"), p, NOW).allowed
	assert not decide(doctor(), rec(department="Orthopaedics"), p, NOW).allowed
	scoped = SharingGroup("HQ only", {"Cardiology", "Nephrology"}, companies={BR})
	assert not decide(doctor(), rec(department="Nephrology"), Policy(sharing_groups=[scoped]), NOW).allowed
	disabled = SharingGroup("off", {"Cardiology", "Nephrology"}, enabled=False)
	assert not decide(doctor(), rec(department="Nephrology"), Policy(sharing_groups=[disabled]), NOW).allowed


def test_no_relationship_denied():
	d = decide(doctor(), rec(), Policy(), NOW)
	assert not d.allowed and d.rule == "no_relationship"


def test_unrestricted_role():
	u = doctor(roles={"Accounts User"}, departments=set(), practitioner=None)
	assert decide(u, rec(), Policy(unrestricted_roles={"Accounts User"}), NOW).allowed


def test_visible_departments():
	p = Policy(sharing_groups=[CARDIO_GROUP])
	assert visible_departments(doctor(), p, "Patient Encounter") == {"Cardiology", "Nephrology"}
	assert visible_departments(doctor(), p, "Vital Signs") == {"Cardiology"}
	assert visible_departments(doctor(), Policy(allow_same_department=False), "Lab Test") == set()
