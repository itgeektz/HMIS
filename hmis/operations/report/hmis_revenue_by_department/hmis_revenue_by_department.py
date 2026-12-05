# Copyright (c) 2026, itgeektz and contributors
"""Revenue by medical department, split by bill-to (payer vs patient), with
clinician fee share and net contribution."""

import frappe
from frappe import _
from frappe.utils import flt


def execute(filters=None):
	f = frappe._dict(filters or {})
	if not (f.company and f.from_date and f.to_date):
		frappe.throw(_("Company, From Date and To Date are required"))
	rows = frappe.db.sql(
		"""select coalesce(v.medical_department, %(none)s) as department,
			sum(case when si.hmis_payer_role = 'Payer' then sii.base_net_amount else 0 end) as payer_revenue,
			sum(case when si.hmis_payer_role = 'Payer' then 0 else sii.base_net_amount end) as patient_revenue,
			count(distinct si.hmis_visit) as visits
		from `tabSales Invoice Item` sii
		join `tabSales Invoice` si on si.name = sii.parent
		left join `tabPatient Visit` v on v.name = si.hmis_visit
		where si.docstatus = 1 and si.company = %(company)s
			and si.posting_date between %(from_date)s and %(to_date)s
			and (si.hmis_visit is not null or si.hmis_patient is not null)
		group by 1 order by 2 desc""",
		dict(f, none=_("Unassigned")),
		as_dict=True,
	)
	fees = {
		r.department: flt(r.fees)
		for r in frappe.db.sql(
			"""select coalesce(medical_department, %(none)s) department, sum(share_amount) fees
			from `tabHMIS Fee Share Entry` where company=%(company)s and status != 'Reversed'
			and posting_date between %(from_date)s and %(to_date)s group by 1""",
			dict(f, none=_("Unassigned")),
			as_dict=True,
		)
	}
	for r in rows:
		r.total = flt(r.payer_revenue) + flt(r.patient_revenue)
		r.fee_share = fees.get(r.department, 0)
		r.net = r.total - r.fee_share
	columns = [
		{"fieldname": "department", "label": _("Medical Department"), "fieldtype": "Link", "options": "Medical Department", "width": 200},
		{"fieldname": "visits", "label": _("Visits"), "fieldtype": "Int", "width": 80},
		{"fieldname": "payer_revenue", "label": _("Payer Revenue"), "fieldtype": "Currency", "width": 140},
		{"fieldname": "patient_revenue", "label": _("Patient Revenue"), "fieldtype": "Currency", "width": 140},
		{"fieldname": "total", "label": _("Total Revenue"), "fieldtype": "Currency", "width": 140},
		{"fieldname": "fee_share", "label": _("Clinician Fee Share"), "fieldtype": "Currency", "width": 140},
		{"fieldname": "net", "label": _("Net Contribution"), "fieldtype": "Currency", "width": 140},
	]
	chart = {
		"data": {"labels": [r.department for r in rows], "datasets": [{"name": _("Payer"), "values": [flt(r.payer_revenue) for r in rows]}, {"name": _("Patient"), "values": [flt(r.patient_revenue) for r in rows]}]},
		"type": "bar",
		"barOptions": {"stacked": 1},
	}
	return columns, rows, None, chart
