"""Lab requests: one per ordered test, created from a bill line (OP) or an IPD charge.

A request waits for a sample; it is grouped into a sample when labels are generated (LAB-005).
Cancelling a bill line or reversing an IPD charge cancels only that request / test (LAB-022).
"""

import frappe
from frappe import _
from frappe.utils import cint

from hmis.lab import common as C


def template_for_item(item_code):
	return frappe.db.get_value("Lab Test Template", {"item": item_code, "disabled": 0}, "name") or frappe.db.get_value(
		"Lab Test Template", {"lab_test_code": item_code, "disabled": 0}, "name")


def _order_from_line(row, fallback):
	"""Encounter that ordered the line when the bill links it, else the bill itself."""
	dt, dn = row.get("reference_dt"), row.get("reference_dn")
	if dt and dn:
		if dt == "Patient Encounter":
			return dt, dn
		if dt == "Service Request" and frappe.db.exists("Service Request", dn):
			enc = frappe.db.get_value("Service Request", dn, "order_group")
			if enc:
				return "Patient Encounter", enc
		if dt == "Lab Prescription" and frappe.db.exists("Lab Prescription", dn):
			return "Patient Encounter", frappe.db.get_value("Lab Prescription", dn, "parent")
	return fallback


def _make(template, patient, company, **kw):
	info = C.template_lab_info(template)
	req = frappe.get_doc({"doctype": "HMIS Lab Request", "template": template, "patient": patient, "company": company,
		"specimen_type": info.hmis_specimen_type, "container": info.hmis_container, "outsourced_in_master": cint(info.hmis_outsourced),
		"status": "Awaiting Sample", **kw})
	req.insert(ignore_permissions=True)
	return req.name


def invoice_submitted(doc, method=None):
	if doc.get("is_return"):
		return cancel_invoice(doc)
	return from_invoice(doc)


def from_invoice(doc, method=None):
	"""Sales Invoice on_submit: a request for each lab line not already requested."""
	if not C.enabled() or not doc.get("patient") or doc.get("is_return"):
		return
	made = []
	for row in doc.items:
		template = template_for_item(row.item_code)
		if not template or frappe.db.exists("HMIS Lab Request", {"bill": doc.name, "bill_item": row.name}):
			continue
		order = _order_from_line(row, ("Sales Invoice", doc.name))
		for _i in range(max(1, cint(row.qty))):
			made.append(_make(template, doc.patient, doc.company, bill=doc.name, bill_item=row.name, visit=doc.get("hmis_visit"),
				order_doctype=order[0], order_name=order[1], ordering_practitioner=row.get("hmis_ordering_practitioner") or doc.get("ref_practitioner")))
	if made:
		C.event("REQUESTED", "Sales Invoice", doc.name, details={"requests": made})
	return made


def cancel_invoice(doc, method=None):
	"""Sales Invoice on_cancel (or a return): cancel the requests / tests of those lines."""
	bill = doc.get("return_against") if doc.get("is_return") else doc.name
	if not bill:
		return
	lines = None
	if doc.get("is_return"):
		lines = {r.get("sales_invoice_item") for r in doc.items if r.get("sales_invoice_item")}
	for r in frappe.get_all("HMIS Lab Request", filters={"bill": bill, "status": ("!=", "Cancelled")}, fields=["name", "bill_item"]):
		if lines is None or r.bill_item in lines:
			cancel_request(r.name, _("Bill {0} cancelled or returned").format(doc.name))


def from_ip_charge(doc, method=None):
	"""HMIS IP Charge after_insert: lab items ordered for an admitted patient go to the ward view."""
	if not C.enabled() or doc.get("source") in ("Return", "Room", "Auto"):
		return
	template = template_for_item(doc.item_code)
	if not template or frappe.db.exists("HMIS Lab Request", {"ip_charge": doc.name}):
		return
	adm = frappe.get_cached_doc("HMIS Admission", doc.admission)
	cp = adm.get("nursing_station") and frappe.db.get_value("HMIS Collection Point", {"nursing_station": adm.nursing_station, "enabled": 1}, "name")
	order = (doc.reference_doctype, doc.reference_name) if doc.get("reference_doctype") and doc.get("reference_name") else ("HMIS IP Charge", doc.name)
	made = [_make(template, adm.patient, adm.company, admission=adm.name, visit=adm.get("visit"), ip_charge=doc.name, collection_point=cp,
		order_doctype=order[0], order_name=order[1], ordering_practitioner=doc.get("ordering_practitioner")) for _i in range(max(1, cint(doc.qty)))]
	C.event("REQUESTED", "HMIS IP Charge", doc.name, details={"requests": made})


def ip_charge_update(doc, method=None):
	if doc.get("status") == "Reversed":
		for r in frappe.get_all("HMIS Lab Request", filters={"ip_charge": doc.name, "status": ("!=", "Cancelled")}, pluck="name"):
			cancel_request(r, _("IPD charge {0} reversed").format(doc.name))


def cancel_request(name, reason):
	"""Cancel one request and its lab test. A test with a result is not cancelled (amend it instead)."""
	req = frappe.get_doc("HMIS Lab Request", name)
	if req.lab_test:
		from hmis.lab import tests

		lt = frappe.get_doc("Lab Test", req.lab_test)
		why = C.L.eligible(tests.state(lt), "cancel")
		if why:
			C.event("CANCEL_REFUSED", "HMIS Lab Request", name, lab_test=lt.name, details=f"{reason}: test {why}")
			frappe.msgprint(_("Lab test {0} was not cancelled: it {1}").format(lt.name, why), indicator="orange")
			return False
		lt.db_set("hmis_lab_status", C.L.CANCELLED)
	req.db_set("status", "Cancelled")
	if req.sample:
		frappe.db.set_value("HMIS Lab Sample Test", {"parent": req.sample, "request": name}, "removed", 1)
	C.event("CANCELLED", "HMIS Lab Request", name, sample=req.sample, lab_test=req.lab_test, details=reason)
	return True


@frappe.whitelist(methods=["POST"])
def create_for_encounter(encounter):
	"""Manual: requests for the lab prescriptions of an encounter (e.g. billed elsewhere)."""
	C.need(C.ROLE_COLLECT + ("Physician",), _("create lab requests"))
	enc = frappe.get_doc("Patient Encounter", encounter)
	made = []
	for row in enc.get("lab_test_prescription") or []:
		if row.get("lab_test_code") and not frappe.db.exists("HMIS Lab Request", {"order_doctype": "Patient Encounter", "order_name": enc.name,
			"template": row.lab_test_code, "status": ("!=", "Cancelled")}):
			made.append(_make(row.lab_test_code, enc.patient, enc.company, order_doctype="Patient Encounter", order_name=enc.name,
				visit=enc.get("hmis_visit"), ordering_practitioner=enc.practitioner))
	return made
