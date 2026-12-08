"""Document events for the inpatient module (wired in hooks.py)."""

import frappe
from frappe import _
from frappe.utils import cint, flt

from hmis.ip import billing
from hmis.ip.admission import OPEN


def admission_validate(doc, method=None):
	if doc.is_new():
		other = frappe.db.get_value("HMIS Admission", {"patient": doc.patient, "status": ["in", OPEN], "name": ["!=", doc.name]}, "name")
		if other:
			frappe.throw(_("Patient already has an open admission {0}").format(other))
		if doc.visit and not doc.company:
			doc.company = frappe.db.get_value("Patient Visit", doc.visit, "company")
	consultants = [m for m in doc.care_team if m.role == "Primary Consultant" and cint(m.active)]
	if len(consultants) > 1:
		frappe.throw(_("Only one active primary consultant; close the previous one"))
	if doc.status == "Admitted" and not consultants:
		frappe.msgprint(_("No primary consultant is set for {0}").format(doc.name), indicator="orange", alert=True)


def emergency_before_insert(doc, method=None):
	from hmis.ip.admission import register_emergency

	register_emergency(doc)


def transfer_validate(doc, method=None):
	if doc.is_new():
		adm = frappe.get_doc("HMIS Admission", doc.admission)
		doc.from_bed = adm.bed
		from hmis.ip.beds import station_for

		doc.to_station = station_for(doc.to_bed)
		if doc.to_bed == adm.bed:
			frappe.throw(_("Patient is already in {0}").format(doc.to_bed))


def deposit_validate(doc, method=None):
	if doc.deposit_type == "Refund":
		if not doc.admission:
			frappe.throw(_("A refund belongs to an admission"))
		avail = billing.deposits_total(doc.admission) - billing.cash_billed(doc.admission)
		if flt(doc.amount) > round(avail, 2) + 0.005:
			frappe.throw(_("Refund {0} is more than the unused advance {1}").format(doc.amount, round(avail, 2)))
		from hmis.engine.inpatient import refund_needs_approval
		from hmis.ip.settings import num

		if refund_needs_approval(doc.amount, num("refund_approval_above", 0)):
			ok = doc.approval and frappe.db.get_value("HMIS Approval Request", doc.approval, ["status", "request_type", "admission"]) == ("Approved", "Refund", doc.admission)
			if not ok:
				frappe.throw(_("This refund needs an approved Refund request"))


def deposit_on_change(doc, method=None):
	if doc.admission:
		billing.refresh_totals(doc.admission)


def charge_validate(doc, method=None):
	doc.amount = flt(doc.qty) * flt(doc.rate)
	if doc.is_new() and not doc.patient:
		doc.patient = frappe.db.get_value("HMIS Admission", doc.admission, "patient")


def settings_on_update(doc, method=None):
	from hmis.ip.settings import clear

	clear()


def approval_validate(doc, method=None):
	if doc.is_new():
		doc.requested_by = doc.requested_by or frappe.session.user


# ------------------------------------------------------------------ money gate on department orders
TEMPLATE_ITEM = {
	"Lab Test": ("template", "Lab Test Template", ("lab_test_code", "item"), ("lab_test_rate",)),
	"Clinical Procedure": ("procedure_template", "Clinical Procedure Template", ("item_code", "item"), ("rate",)),
	"Radiology Examination": ("radiology_examination_template", "Radiology Examination Template", ("item_code", "item"), ("rate",)),
}


def _order_item(doc):
	spec = TEMPLATE_ITEM.get(doc.doctype)
	if not spec or not doc.get(spec[0]):
		return None, None
	tdt = spec[1]
	if not frappe.db.exists("DocType", tdt):
		return None, None
	meta = frappe.get_meta(tdt)
	item = next((frappe.db.get_value(tdt, doc.get(spec[0]), f) for f in spec[2] if meta.has_field(f)), None)
	rate = next((frappe.db.get_value(tdt, doc.get(spec[0]), f) for f in spec[3] if meta.has_field(f)), None)
	return item, rate


def _admission_for(doc):
	if not doc.get("patient"):
		return None
	name = frappe.db.get_value("HMIS Admission", {"patient": doc.patient, "status": ["in", ["Admitted", "Discharge Initiated"]]}, "name")
	return frappe.get_doc("HMIS Admission", name) if name else None


def order_before_insert(doc, method=None):
	adm = _admission_for(doc)
	if not adm or doc.flags.hmis_skip_gate:
		return
	item, rate = _order_item(doc)
	if not item:
		return
	res = billing.check_or_throw(adm, item, 1, rate, doc.doctype)
	doc.flags.hmis_gate = (adm.name, item, rate, res.state)


def order_after_insert(doc, method=None):
	g = doc.flags.get("hmis_gate")
	if not g:
		return
	adm = frappe.get_doc("HMIS Admission", g[0])
	if not frappe.db.exists("HMIS IP Charge", {"reference_doctype": doc.doctype, "reference_name": doc.name, "status": "Active"}):
		c = billing.post_charge(adm, g[1], 1, g[2], "Order", (doc.doctype, doc.name), gated=False)
		frappe.db.set_value("HMIS IP Charge", c, "gate_state", g[3])


def order_on_cancel(doc, method=None):
	for c in frappe.get_all("HMIS IP Charge", filters={"reference_doctype": doc.doctype, "reference_name": doc.name, "status": "Active"}, pluck="name"):
		try:
			billing.reverse_charge(c, _("{0} cancelled").format(doc.name))
		except frappe.ValidationError:
			pass
