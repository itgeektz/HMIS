"""Bed status master, reservations, housekeeping and the bed board."""

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, now_datetime

from hmis.engine import inpatient as I
from hmis.ip.settings import num


def seed_statuses():
	for i, (name, colour, occ, book, nxt) in enumerate(I.DEFAULT_BED_STATUSES):
		if not frappe.db.exists("HMIS Bed Status", name):
			frappe.get_doc({"doctype": "HMIS Bed Status", "status_name": name, "colour": colour, "is_occupied": int(occ),
				"bookable": int(book), "next_allowed": "\n".join(nxt), "sort_order": i}).insert(ignore_permissions=True)


def statuses():
	rows = frappe.get_all("HMIS Bed Status", fields=["name", "is_occupied", "bookable", "next_allowed"])
	if not rows:
		seed_statuses()
		rows = frappe.get_all("HMIS Bed Status", fields=["name", "is_occupied", "bookable", "next_allowed"])
	return {r.name: I.BedStatus(r.name, bool(r.is_occupied), bool(r.bookable),
		{x.strip() for x in (r.next_allowed or "").splitlines() if x.strip()}) for r in rows}


def status_of(bed):
	return frappe.db.get_value("Healthcare Service Unit", bed, "hmis_bed_status") or "Vacant Clean"


def station_for(bed):
	return frappe.db.get_value("HMIS Station Bed", {"service_unit": bed, "parenttype": "HMIS Nursing Station"}, "parent")


def set_status(bed, new, admission=None, keep_admission=False):
	st = statuses()
	try:
		I.check_bed_transition(st, status_of(bed), new)
	except I.RuleStop as e:
		frappe.throw(str(e), title=_("Bed {0}").format(bed))
	values = {"hmis_bed_status": new, "hmis_nursing_station": station_for(bed)}
	if not keep_admission:
		values["hmis_admission"] = admission if st[new].occupied or new == "Reserved" else None
	meta = frappe.get_meta("Healthcare Service Unit")
	if meta.has_field("occupancy_status") and frappe.db.get_value("Healthcare Service Unit", bed, "inpatient_occupancy"):
		values["occupancy_status"] = "Occupied" if st[new].occupied or new == "Reserved" else "Vacant"
	frappe.db.set_value("Healthcare Service Unit", bed, values)
	frappe.publish_realtime("hmis_bed_board", {"bed": bed, "status": new})


def check_bookable(bed, patient=None):
	st = statuses()
	cur = status_of(bed)
	if not st.get(cur, I.BedStatus(cur)).bookable:
		frappe.throw(_("Bed {0} is {1} and cannot be booked").format(bed, cur))
	if frappe.db.get_value("Healthcare Service Unit", bed, "is_group"):
		frappe.throw(_("{0} is a ward or room, not a bed").format(bed))
	g = frappe.db.get_value("Healthcare Service Unit", bed, "hmis_bed_gender")
	if patient and g and g != "Any":
		sex = frappe.db.get_value("Patient", patient, "sex")
		if sex and sex != g:
			frappe.throw(_("Bed {0} is for {1} patients").format(bed, g))


def reservation_end():
	return add_to_date(now_datetime(), minutes=cint(num("bed_reserve_minutes", 120)) or 120)


def expire_reservations():
	"""Scheduler: a reserved bed whose patient has not arrived goes back to Vacant Clean."""
	for a in frappe.get_all("HMIS Admission", filters={"status": "Bed Reserved", "reserved_until": ["<", now_datetime()]}, fields=["name", "bed"]):
		if a.bed and status_of(a.bed) == "Reserved":
			set_status(a.bed, "Vacant Clean")
		frappe.db.set_value("HMIS Admission", a.name, {"status": "Requested", "bed": None, "reserved_until": None})
		frappe.get_doc("HMIS Admission", a.name).add_comment("Info", _("Bed reservation expired"))


def vacate(bed, admission, isolation=False):
	"""Patient left the bed: it needs cleaning before it can be booked."""
	set_status(bed, "Vacated Dirty", admission)
	frappe.get_doc({"doctype": "HMIS Housekeeping Task", "bed": bed, "admission": admission,
		"isolation_clean": int(bool(isolation or frappe.db.get_value("Healthcare Service Unit", bed, "hmis_isolation")))}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def housekeeping(task, action):
	t = frappe.get_doc("HMIS Housekeeping Task", task)
	t.check_permission("write")
	if action == "start":
		set_status(t.bed, "Housekeeping")
		t.db_set({"status": "In Progress", "started_on": now_datetime(), "assigned_to": t.assigned_to or frappe.session.user})
	elif action == "done":
		if t.status == "Open":
			set_status(t.bed, "Housekeeping")
		set_status(t.bed, "Vacant Clean")
		t.db_set({"status": "Done", "finished_on": now_datetime()})
	return t.status


@frappe.whitelist(methods=["POST"])
def block_bed(bed, reason, unblock=0):
	frappe.only_for(("HMIS Administrator", "System Manager", "HMIS Nurse"))
	set_status(bed, "Vacant Clean" if cint(unblock) else "Blocked")
	frappe.get_doc("Healthcare Service Unit", bed).add_comment("Info", reason)


@frappe.whitelist()
def bed_board(station=None, parent=None):
	"""Every bed with status colour, patient and payer, grouped by ward/room."""
	st = {r.name: r for r in frappe.get_all("HMIS Bed Status", fields=["name", "colour", "is_occupied", "bookable", "sort_order"])}
	filters = {"is_group": 0, "inpatient_occupancy": 1} if frappe.get_meta("Healthcare Service Unit").has_field("inpatient_occupancy") else {"is_group": 0}
	if parent:
		filters["parent_healthcare_service_unit"] = parent
	if station:
		filters["name"] = ["in", [r.service_unit for r in frappe.get_all("HMIS Station Bed", filters={"parent": station}, fields=["service_unit"])] or [""]]
	beds = frappe.get_all("Healthcare Service Unit", filters=filters,
		fields=["name", "healthcare_service_unit_name as label", "parent_healthcare_service_unit as ward", "service_unit_type as room_type",
			"hmis_bed_status as status", "hmis_admission as admission", "hmis_nursing_station as station", "hmis_bed_gender as gender", "hmis_isolation as isolation"],
		order_by="parent_healthcare_service_unit, name")
	adm = {a.name: a for a in frappe.get_all("HMIS Admission", filters={"name": ["in", [b.admission for b in beds if b.admission] or [""]]},
		fields=["name", "patient", "patient_name", "status", "emergency", "admitted_on"])}
	for b in beds:
		b.status = b.status or "Vacant Clean"
		b.colour = (st.get(b.status) or {}).get("colour")
		a = adm.get(b.admission)
		b.patient_name = a.patient_name if a else None
		b.admission_status = a.status if a else None
	counts = {}
	for b in beds:
		counts[b.status] = counts.get(b.status, 0) + 1
	return {"beds": beds, "counts": counts, "statuses": sorted(st.values(), key=lambda r: r.sort_order or 0)}
