"""Unlimited multi-payer billing on a visit (SHA first at tariff, insurers in
order, cash last), with credit limits and the insurer visit ID rule."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

from hmis.dha.settings import dha, on
from hmis.engine import multipayer as MP
from hmis.engine.order_checks import check_orders
from hmis.utils.orders import build_context, build_lines, load_plan, load_policy, price_for

KIND = {"SHA": MP.SHA, "Insurer": MP.INSURER, "Corporate": MP.CORPORATE, "Cash": MP.CASH}


def validate_visit_payers(v):
	"""Patient Visit validate: order rules, insurer visit ID, default credit limits."""
	if not on("feature_multipayer") or not v.get("payers"):
		return
	rows = [r for r in v.payers if cint(r.active)]
	try:
		MP.validate_payers([MP.Payer(f"{r.payer_type}:{r.payer_plan or r.idx}", KIND[r.payer_type], r.payer_plan or r.payer_type) for r in rows])
	except MP.PayerSetupError as e:
		frappe.throw(str(e), title=_("Payer order"))
	for r in rows:
		if r.payer_type in ("Insurer", "Corporate"):
			if not r.payer_plan:
				frappe.throw(_("Row {0}: select the payer plan").format(r.idx))
			plan = frappe.get_cached_doc("HMIS Payer Plan", r.payer_plan)
			if cint(plan.get("requires_insurer_visit_id")) and not r.insurer_visit_id:
				frappe.throw(_("{0} requires the insurer portal visit ID at registration").format(plan.name))
			if not r.credit_limit and on("feature_credit_limits"):
				r.credit_limit = flt(plan.get("default_credit_limit_ip") if v.get("service_type") == "INPATIENT" else plan.get("default_credit_limit_op"))
			if not r.alert_threshold_pct:
				r.alert_threshold_pct = flt(plan.get("credit_alert_pct")) or 80
			if plan.get("covers_prior_copay") and not r.covers_prior_copay:
				r.covers_prior_copay = 1


def build_payers(v, lines):
	"""Engine payers with per-line terms: SHA tariff from mappings, insurer
	coverage from each plan's rules."""
	from hmis.dha.terminology import resolve_sha_for_item

	out = []
	enc = frappe.get_doc("Patient Encounter", v.encounter) if v.encounter else None
	order_lines = build_lines(enc) if enc else []
	setting = "IP" if v.get("service_type") == "INPATIENT" else "OP"
	for r in [x for x in v.payers if cint(x.active)]:
		p = MP.Payer(f"{r.payer_type}:{r.payer_plan or r.idx}", KIND[r.payer_type], r.payer_plan or r.payer_type,
			credit_limit=flt(r.credit_limit) if (on("feature_credit_limits") and flt(r.credit_limit)) else None,
			credit_used=flt(r.credit_used), alert_threshold_pct=flt(r.alert_threshold_pct) or 80, covers_prior_copay=bool(cint(r.covers_prior_copay)))
		if r.payer_type == "SHA":
			consent = sha_consent_state(v)
			for ln in lines:
				if consent:
					# no SHA claim consent (OTP / fingerprint failed or not taken): SHA must not be billed
					p.terms[ln.key] = MP.LineTerms(covered=False, excluded_reason=consent)
					continue
				res = resolve_sha_for_item(ln.item_code, setting, v.get("sha_scheme") or "UHC")
				if not res.code:
					p.terms[ln.key] = MP.LineTerms(covered=False, excluded_reason=res.reason)
					continue
				kind, tariff = frappe.db.get_value("SHA Intervention", res.code, ["kind", "tariff"]) or (None, 0)
				if kind == "capitation":
					# PHC capitation is paid per member, never per line on a fee-for-service bill
					p.terms[ln.key] = MP.LineTerms(covered=False, excluded_reason=f"{res.code} is capitation: not billed per line")
					continue
				tariff = flt(tariff)
				if not tariff:
					p.terms[ln.key] = MP.LineTerms(covered=False, excluded_reason=f"{res.code} has no tariff: read it from SHA before billing")
					continue
				pre = frappe.db.get_value("SHA Intervention", res.code, "needs_preauth")
				ok = not pre or bool(frappe.db.exists("SHA Preauth", {"visit": v.name, "intervention": res.code, "status": "FINALISED"}))
				p.terms[ln.key] = MP.LineTerms(tariff_unit=tariff or None, preauth_ok=ok)
		elif r.payer_type in ("Insurer", "Corporate") and enc:
			plan, policy = load_plan(r.payer_plan), load_policy(r.patient_policy) if r.patient_policy else None
			ctx = build_context(enc, order_lines)
			ctx.plan, ctx.policy = plan, policy
			res = check_orders(order_lines, ctx)
			by_item = {x.item_code: x for x in res.lines}
			for ln in lines:
				x = by_item.get(ln.item_code)
				if not x or x.payer == "Patient":
					p.terms[ln.key] = MP.LineTerms(covered=False)
				else:
					p.terms[ln.key] = MP.LineTerms(coverage_pct=x.coverage_pct or 100, copay_amount=x.copay_amount,
						preauth_ok=not any(i.code == "PREAUTH_REQUIRED" for i in x.issues))
		out.append(p)
	return out


def sha_consent_state(v):
	"""None when SHA may be billed; otherwise the reason it may not."""
	claim = v.get("sha_claim")
	if not claim:
		return "SHA claim consent not obtained (OTP / fingerprint): SHA cannot be billed"
	status = frappe.db.get_value("SHA Claim", claim, "status")
	if status in ("Cancelled", "Rejected", "Draft"):
		return f"SHA claim {claim} is {status}: SHA cannot be billed"
	return None


def bill_lines(v):
	if not v.encounter:
		frappe.throw(_("Visit {0} has no encounter yet").format(v.name))
	enc = frappe.get_doc("Patient Encounter", v.encounter)
	pl = frappe.db.get_single_value("Selling Settings", "selling_price_list")
	return [MP.BillLine(ln.row_name, ln.item_code, ln.qty, price_for(ln.item_code, pl)) for ln in build_lines(enc)]


@frappe.whitelist()
def preview(visit):
	v = frappe.get_doc("Patient Visit", visit)
	v.check_permission("read")
	lines = bill_lines(v)
	out = MP.split(lines, build_payers(v, lines))
	payers = sorted({a.payer for a in out.allocations}, key=lambda k: [a.payer for a in out.allocations].index(k))
	return {
		"payers": [{"payer": k, "total": float(out.total_for(k))} for k in payers],
		"lines": [{"line": ln.key, "item_code": ln.item_code, "amount": float(ln.amount),
			"split": [{"payer": a.payer, "amount": float(a.amount), "reason": a.reason} for a in out.by_line(ln.key)]} for ln in lines],
		"alerts": out.alerts,
	}


@frappe.whitelist(methods=["POST"])
def make_invoices(visit):
	"""One draft Sales Invoice per payer (SHA at tariff, each insurer, cash)."""
	v = frappe.get_doc("Patient Visit", visit)
	v.check_permission("write")
	frappe.has_permission("Sales Invoice", "create", throw=True)
	if on("feature_multipayer") and any(r.payer_type == "SHA" and cint(r.active) for r in v.payers):
		reason = sha_consent_state(v)
		if reason:
			frappe.throw(_("{0}. Finish consent, or remove SHA from this visit's payers, before creating invoices. The patient can still be seen.").format(reason),
				title=_("SHA consent pending"))
	lines = bill_lines(v)
	payers = build_payers(v, lines)
	out = MP.split(lines, payers)
	by_line = {ln.key: ln for ln in lines}
	created = {}
	for key in sorted({a.payer for a in out.allocations}):
		allocs = [a for a in out.allocations if a.payer == key]
		customer = _customer_for(v, key)
		si = frappe.new_doc("Sales Invoice")
		si.update({"customer": customer, "company": v.company, "posting_date": nowdate(), "due_date": nowdate(), "ignore_pricing_rule": 1,
			"hmis_patient": v.patient, "hmis_visit": v.name, "hmis_payer_role": "Patient" if key == "cash" or key.startswith("Cash") else "Payer"})
		plan = key.split(":", 1)[1] if ":" in key and not key.startswith("SHA") and not key.startswith("Cash") else None
		if plan and frappe.db.exists("HMIS Payer Plan", plan):
			si.hmis_payer_plan = plan
		for a in allocs:
			ln = by_line[a.line]
			si.append("items", {"item_code": ln.item_code, "qty": ln.qty, "rate": float(a.amount) / float(ln.qty or 1), "hmis_payer_share_reason": a.reason[:140]})
		si.set_missing_values()
		for row, a in zip(si.items, allocs):
			row.rate = float(a.amount) / float(row.qty or 1)
			row.amount = float(a.amount)
		si.calculate_taxes_and_totals()
		si.flags.hmis_payer_checked = True
		si.insert()
		created[key] = si.name
	for r in v.payers:
		k = f"{r.payer_type}:{r.payer_plan or r.idx}"
		if k in out.credit_used:
			r.credit_used = float(out.credit_used[k])
	v.flags.ignore_permissions = True
	v.save()
	if out.alerts:
		frappe.msgprint("<br>".join(out.alerts), title=_("Payer alerts"), indicator="orange")
	return created


def _customer_for(v, key):
	if key == "cash" or key.startswith("Cash"):
		c = frappe.db.get_value("Patient", v.patient, "customer")
		if not c:
			frappe.throw(_("Patient {0} has no linked Customer").format(v.patient))
		return c
	if key.startswith("SHA"):
		c = dha().sha_customer
		if not c:
			frappe.throw(_("Set the SHA Customer in DHA Settings"))
		return c
	return frappe.db.get_value("HMIS Payer Plan", key.split(":", 1)[1], "payer")
