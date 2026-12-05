"""Clinician fee sharing: accrue on invoice submit, reverse on cancel, pay out
through HRMS payroll (Additional Salary) for employees or a Purchase Invoice
for visiting practitioners (Healthcare Practitioner.supplier)."""

from __future__ import annotations

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

from hmis import compat
from hmis.engine import workforce as W
from hmis.utils.context import settings


def _rules(company, on_date):
	rows = frappe.get_all(
		"HMIS Fee Share Rule",
		filters={"company": company, "enabled": 1},
		fields=["name", "applies_to_type", "applies_to", "practitioner", "medical_department", "share_pct", "fixed_amount", "basis", "priority", "valid_from", "valid_till"],
	)
	d = getdate(on_date)
	return [
		W.FeeRule(r.name, r.applies_to_type, r.applies_to or "", r.practitioner, r.medical_department, flt(r.share_pct), flt(r.fixed_amount), r.basis, int(r.priority or 0))
		for r in rows
		if (not r.valid_from or getdate(r.valid_from) <= d) and (not r.valid_till or getdate(r.valid_till) >= d)
	]


def _source(si):
	"""Practitioner and department of the visit behind the invoice."""
	practitioner = dept = None
	if si.get("hmis_visit"):
		practitioner, dept = frappe.db.get_value("Patient Visit", si.hmis_visit, ["practitioner", "medical_department"]) or (None, None)
	if not practitioner and si.meta.has_field("ref_practitioner"):
		practitioner = si.get("ref_practitioner")
	if practitioner and not dept:
		dept = frappe.db.get_value("Healthcare Practitioner", practitioner, "department")
	return practitioner, dept


def accrue(si, method=None):
	"""Sales Invoice on_submit."""
	if not compat.doctype_exists("HMIS Fee Share Entry"):
		return
	practitioner, dept = _source(si)
	if not practitioner:
		return
	rules = _rules(si.company, si.posting_date)
	if not rules:
		return
	lines = [
		W.FeeLine(row.item_code, flt(row.qty), flt(row.net_amount or row.amount), practitioner, dept, row.item_group, row.get("hmis_order_kind"), row.name)
		for row in si.items
	]
	employee, supplier = frappe.db.get_value("Healthcare Practitioner", practitioner, ["employee", "supplier"]) or (None, None)
	for share in W.compute_fee_shares(rules, lines):
		item = next(r for r in si.items if r.name == share.reference)
		frappe.get_doc(
			{
				"doctype": "HMIS Fee Share Entry",
				"practitioner": practitioner,
				"employee": employee,
				"supplier": supplier,
				"company": si.company,
				"posting_date": si.posting_date,
				"status": "Accrued" if share.basis == W.BILLED else "Awaiting Payment",
				"basis": share.basis,
				"rule": share.rule,
				"sales_invoice": si.name,
				"item_code": item.item_code,
				"medical_department": dept,
				"base_amount": float(share.base_amount),
				"share_amount": float(share.share_amount),
			}
		).insert(ignore_permissions=True)


def reverse(si, method=None):
	"""Sales Invoice on_cancel: unpaid shares are reversed; paid ones get a negative entry for the next payout."""
	for e in frappe.get_all("HMIS Fee Share Entry", filters={"sales_invoice": si.name, "status": ("!=", "Reversed")}, fields=["*"]):
		if e.status == "Paid":
			frappe.get_doc(
				{
					"doctype": "HMIS Fee Share Entry",
					**{k: e[k] for k in ("practitioner", "employee", "supplier", "company", "basis", "rule", "sales_invoice", "item_code", "medical_department")},
					"posting_date": nowdate(),
					"status": "Accrued",
					"base_amount": -flt(e.base_amount),
					"share_amount": -flt(e.share_amount),
				}
			).insert(ignore_permissions=True)
		else:
			frappe.db.set_value("HMIS Fee Share Entry", e.name, "status", "Reversed")


def release_collected(company=None):
	"""Move 'Awaiting Payment' shares to 'Accrued' once their invoice is fully paid."""
	filters = {"status": "Awaiting Payment"}
	if company:
		filters["company"] = company
	n = 0
	for e in frappe.get_all("HMIS Fee Share Entry", filters=filters, fields=["name", "sales_invoice"]):
		out = frappe.db.get_value("Sales Invoice", e.sales_invoice, "outstanding_amount")
		if W.payable(W.COLLECTED, out):
			frappe.db.set_value("HMIS Fee Share Entry", e.name, "status", "Accrued")
			n += 1
	return n


@frappe.whitelist(methods=["POST"])
def run_payout(company, to_date=None, payroll_date=None):
	"""Roll accrued shares up to ``to_date`` into one Additional Salary per employee
	and one draft Purchase Invoice per visiting practitioner's supplier."""
	if not (frappe.has_permission("Additional Salary", "create") or frappe.has_permission("Purchase Invoice", "create")):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	release_collected(company)
	to_date = to_date or nowdate()
	entries = frappe.get_all(
		"HMIS Fee Share Entry",
		filters={"company": company, "status": "Accrued", "posting_date": ("<=", to_date)},
		fields=["name", "practitioner", "employee", "supplier", "share_amount"],
	)
	by_emp, by_sup, skipped = defaultdict(list), defaultdict(list), []
	for e in entries:
		if e.employee:
			by_emp[e.employee].append(e)
		elif e.supplier:
			by_sup[e.supplier].append(e)
		else:
			skipped.append(e.practitioner)
	s = settings()
	created = {"additional_salary": [], "purchase_invoice": [], "skipped_practitioners": sorted(set(skipped))}
	currency = frappe.get_cached_value("Company", company, "default_currency")
	for emp, rows in by_emp.items():
		amount = sum(flt(r.share_amount) for r in rows)
		if amount <= 0:
			continue
		if not s.get("fee_salary_component"):
			frappe.throw(_("Set Fee Salary Component in HMIS Settings"))
		ads = frappe.get_doc(
			{
				"doctype": "Additional Salary",
				"employee": emp,
				"company": company,
				"currency": currency,
				"salary_component": s.fee_salary_component,
				"amount": amount,
				"payroll_date": payroll_date or to_date,
				"overwrite_salary_structure_amount": 0,
			}
		)
		ads.insert(ignore_permissions=True)
		ads.submit()
		_mark_paid(rows, "Additional Salary", ads.name)
		created["additional_salary"].append(ads.name)
	for sup, rows in by_sup.items():
		amount = sum(flt(r.share_amount) for r in rows)
		if amount <= 0:
			continue
		if not s.get("fee_payout_item"):
			frappe.throw(_("Set Fee Payout Item in HMIS Settings"))
		pi = frappe.get_doc(
			{
				"doctype": "Purchase Invoice",
				"supplier": sup,
				"company": company,
				"posting_date": nowdate(),
				"bill_no": f"FEES-{to_date}",
				"items": [{"item_code": s.fee_payout_item, "qty": 1, "rate": amount, "description": _("Clinician fee share up to {0}").format(to_date)}],
			}
		)
		pi.set_missing_values()
		pi.insert(ignore_permissions=True)
		_mark_paid(rows, "Purchase Invoice", pi.name)
		created["purchase_invoice"].append(pi.name)
	return created


def _mark_paid(rows, doctype, name):
	for r in rows:
		frappe.db.set_value("HMIS Fee Share Entry", r.name, {"status": "Paid", "payout_doctype": doctype, "payout_name": name})
