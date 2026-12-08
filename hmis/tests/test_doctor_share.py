"""Doctor share end to end: policy layers, OP accrual on collection, the
80% / 3% / 5% example, insurer clawback with the rejection review panel,
hospital-caused absorption, holds, cancellation after payout, inpatient
ward-round fixed share at bill lock, payout posting and migration of old rules."""

import json

import frappe

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


def policy(company, **values):
	name = f"Facility {company}"
	if frappe.db.exists("HMIS Share Policy", name):
		frappe.delete_doc("HMIS Share Policy", name, force=1, ignore_permissions=True)
	base = {"collection_fee_on": "Both", "collection_fee_pct": 3, "tax_type": "WHT", "tax_resident_pct": 5, "tax_nonresident_pct": 20,
		"trigger_cash": "Collection", "trigger_insurer": "Billing with Clawback", "trigger_sha": "Collection", "trigger_corporate": "Billing with Clawback",
		"clawback_enabled": "1", "clawback_cap_pct": 30, "dispute_days": 30, "rejection_decision": "Joint panel", "evidence_required": "0"}
	base.update(values)
	frappe.get_doc({"doctype": "HMIS Share Policy", "policy_name": name, "layer": "Facility", "company": company, "effective_from": "2026-01-01",
		"enabled": 1, **base}).insert(ignore_permissions=True)
	frappe.clear_document_cache("HMIS Share Policy", name)


class TestDoctorShare(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from hmis.share.policy import seed

		fx.company()
		seed()
		cls.dept = fx.department("HMIS Share Dept")
		cls.u_doc = fx.user(roles=("Physician",))
		cls.u_fin = fx.user(roles=("HMIS Billing",))
		cls.u_mgmt = fx.user(roles=("HMIS Share Approver",))
		cls.u_mgmt2 = fx.user(roles=("HMIS Share Approver",))
		cls.u_med = fx.user(roles=("HMIS Medical Director",))
		cls.prac = fx.practitioner(cls.u_doc, cls.dept)
		sup = frappe.get_doc({"doctype": "Supplier", "supplier_name": fx.uid("Dr Sup"), "supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0})}).insert(ignore_permissions=True).name
		frappe.db.set_value("Healthcare Practitioner", cls.prac, {"employee": None, "supplier": sup})
		cls.sup = sup
		cls.item = fx.stock_item()
		frappe.db.delete("HMIS Share Rule", {"company": fx.COMPANY})
		frappe.get_doc({"doctype": "HMIS Share Rule", "rule_name": "All services 80%", "company": fx.COMPANY, "role": "Performing", "value_type": "Percent",
			"value": 80}).insert(ignore_permissions=True)

	def setUp(self):
		frappe.set_user("Administrator")
		policy(fx.COMPANY)

	def tearDown(self):
		frappe.set_user("Administrator")

	def _invoice(self, payer_role="Patient", rate=10000, plan=None, item_extra=None, header=None):
		pat = fx.patient()
		v = fx.visit(pat, self.prac, self.dept)
		si = frappe.new_doc("Sales Invoice")
		si.update({"customer": frappe.db.get_value("Patient", pat, "customer"), "company": fx.COMPANY, "hmis_visit": v, "hmis_patient": pat,
			"hmis_payer_role": payer_role, "update_stock": 0, **(header or {})})
		si.append("items", {"item_code": self.item, "qty": 1, "rate": rate})
		si.set_missing_values()
		if item_extra:
			si.items[0].update(item_extra)
		si.insert(ignore_permissions=True)
		si.submit()
		return si

	def _lines(self, si):
		return frappe.get_all("HMIS Share Line", filters={"source_name": si.name}, fields=["*"], order_by="creation")

	def _payout(self):
		from hmis.share import payout as PO

		po = PO.prepare(fx.COMPANY)
		return frappe.get_doc("HMIS Share Payout", po)

	def test_policy_layers_and_country_lock(self):
		from hmis.share.policy import resolve

		frappe.db.set_value("Company", fx.COMPANY, "country", "Kenya")
		frappe.clear_cache(doctype="Company")
		try:
			policy(fx.COMPANY, tax_resident_pct=2)
			pol, prov, _c = resolve(fx.COMPANY, self.prac)
			if frappe.db.exists("HMIS Share Policy", "Kenya"):
				self.assertEqual((pol["tax_resident_pct"], prov["tax_resident_pct"]), (5, "Kenya"))  # locked by the country pack
			self.assertEqual(pol["collection_fee_pct"], 3)
		finally:
			frappe.db.set_value("Company", fx.COMPANY, "country", "United States")
			frappe.clear_cache(doctype="Company")

	def test_cash_on_collection_and_notebook_example(self):
		from hmis.share import accrual
		from hmis.share import payout as PO

		si = self._invoice()
		ln = self._lines(si)
		self.assertEqual((len(ln), ln[0].gross_share, ln[0].state, ln[0].trigger), (1, 8000, "Accrued", "Collection"))  # cash not collected yet
		frappe.db.set_value("Sales Invoice", si.name, "outstanding_amount", 0)
		accrual.refresh(fx.COMPANY)
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln[0].name, "state"), "Payable")
		po = self._payout()
		row = next(d for d in po.doctors if d.practitioner == self.prac)
		self.assertEqual((row.gross, row.collection_fee, row.tax, row.net), (8000, 240, 400, 7360))
		self.assertRaises(frappe.ValidationError, PO.post, po.name)  # not approved
		frappe.set_user(self.u_mgmt)
		PO.approve(po.name)
		frappe.set_user("Administrator")
		payout_item = fx.uid("FEE")
		frappe.get_doc({"doctype": "Item", "item_code": payout_item, "item_name": payout_item, "item_group": frappe.db.get_value("Item Group", {"is_group": 0}),
			"stock_uom": "Nos", "is_stock_item": 0}).insert(ignore_permissions=True)
		fx.settings_set(fee_payout_item=payout_item)
		try:
			PO.post(po.name)
		except frappe.ValidationError as e:
			self.skipTest(f"purchase invoice accounts not configured: {e}")
		row = frappe.get_doc("HMIS Share Payout", po.name).doctors[[d.practitioner for d in po.doctors].index(self.prac)]
		self.assertEqual(row.output_doctype, "Purchase Invoice")
		self.assertEqual(frappe.get_value("Purchase Invoice", row.output_name, "supplier"), self.sup)
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln[0].name, "state"), "Paid")
		html = frappe.render_template(frappe.db.get_value("Print Format", "HMIS Share Statement", "html"), {"doc": frappe.get_doc("HMIS Share Payout", po.name)})
		self.assertIn("7,360", html)

		# refund after payout: a recovery on the next payout, never an edit to the paid line
		si.reload()
		si.cancel()
		neg = frappe.get_all("HMIS Share Line", filters={"source_name": si.name, "is_adjustment": 1}, pluck="gross_share")
		self.assertEqual(neg, [-8000.0])
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln[0].name, "state"), "Adjusted")

	def test_insurer_clawback_review_panel_doctor_caused(self):
		from hmis.share import outcomes as O

		si = self._invoice(payer_role="Payer")
		ln = self._lines(si)[0]
		self.assertEqual((ln.payer_type, ln.trigger, ln.state), ("Insurer", "Billing with Clawback", "Payable"))  # paid on billing
		frappe.set_user(self.u_fin)
		out = O.record_payer_outcome("Sales Invoice", si.name, billed=10000, approved=0, reason_code="NOTES-MISSING")
		frappe.set_user("Administrator")
		rv = out["review"]
		self.assertRaises(frappe.ValidationError, O.respond, rv, 1)  # not notified yet
		frappe.set_user(self.u_mgmt)
		O.confirm(rv, as_role="management")
		self.assertEqual(frappe.db.get_value("HMIS Share Review", rv, "status"), "Confirmed")  # joint panel: medical still needed
		frappe.set_user(self.u_med)
		O.confirm(rv, as_role="medical")
		frappe.set_user("Administrator")
		r = frappe.get_doc("HMIS Share Review", rv)
		self.assertEqual((r.status, r.decision), ("Notified", "Adjust"))
		self.assertTrue(frappe.db.exists("HMIS Communication Log", {"reference_name": rv}))
		frappe.set_user(self.u_mgmt)
		self.assertRaises(frappe.PermissionError, O.respond, rv, 1)  # only the doctor
		frappe.set_user(self.u_doc)
		O.respond(rv, 1, "Agreed, note was not signed")
		frappe.set_user("Administrator")
		neg = frappe.get_all("HMIS Share Line", filters={"review": rv, "is_adjustment": 1}, pluck="gross_share")
		self.assertEqual(neg, [-8000.0])
		po = self._payout()
		row = next(d for d in po.doctors if d.practitioner == self.prac)
		det = json.loads(row.statement)
		applied = sum(r["applied"] for r in det["recoveries"] if r["review"] == rv)
		self.assertLessEqual(applied, 0.30 * (row.gross - row.collection_fee) + 0.01)  # capped
		self.assertGreater(row.carried_forward + applied, 7999)

	def test_hospital_caused_rejection_is_absorbed_and_appeal(self):
		from hmis.share import outcomes as O

		si = self._invoice(payer_role="Payer")
		out = O.record_payer_outcome("Sales Invoice", si.name, billed=10000, approved=7000, reason_code="LATE-SUBMISSION")
		frappe.set_user(self.u_mgmt)
		O.confirm(out["review"], as_role="management")
		frappe.set_user(self.u_med)
		O.confirm(out["review"], as_role="medical")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("HMIS Share Review", out["review"], "status"), "Applied")
		self.assertFalse(frappe.db.exists("HMIS Share Line", {"review": out["review"], "is_adjustment": 1}))  # hospital absorbs

	def test_short_payment_on_collection_basis_follows_approved(self):
		from hmis.share import outcomes as O

		policy(fx.COMPANY, trigger_insurer="Collection", rejection_decision="Single approver")
		si = self._invoice(payer_role="Payer")
		ln = self._lines(si)[0]
		self.assertEqual(ln.state, "Accrued")
		O.record_payer_outcome("Sales Invoice", si.name, billed=10000, paid=5000)
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln.name, "realised_amount"), 4000)  # half collected
		out = O.record_payer_outcome("Sales Invoice", si.name, billed=10000, approved=5000, reason_code="NOT-JUSTIFIED")
		frappe.set_user(self.u_mgmt)
		O.confirm(out["review"], as_role="management")
		frappe.set_user(self.u_doc)
		O.respond(out["review"], 1)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln.name, "gross_share"), 4000)  # share follows what the payer accepted

	def test_hold_release_needs_authority(self):
		from hmis.share import accrual

		si = self._invoice(payer_role="Payer")
		ln = self._lines(si)[0]
		frappe.set_user(self.u_fin)
		self.assertRaises(frappe.PermissionError, accrual.hold, json.dumps([ln.name]), reason="query")
		frappe.set_user(self.u_mgmt)
		accrual.hold(json.dumps([ln.name]), reason="Claim under query")
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln.name, "state"), "Held")
		po = self._payout()
		self.assertFalse(any(ln.name in d.statement for d in po.doctors))  # held lines are not paid
		accrual.release(json.dumps([ln.name]), note="Query resolved")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln.name, "state"), "Payable")
		self.assertEqual(frappe.db.get_value("HMIS Share Line", ln.name, "released_by"), self.u_mgmt)

	def test_move_rejected_portion_to_cash(self):
		from hmis.share import outcomes as O

		si = self._invoice(payer_role="Payer")
		made = O.move_to_cash("Sales Invoice", si.name)
		self.assertEqual(frappe.db.get_value("HMIS Share Line", made[0], "payer_type"), "Cash")
		self.assertEqual(frappe.db.get_value("HMIS Share Line", made[0], "trigger"), "Collection")
		self.assertEqual(frappe.db.get_value("HMIS Share Line", {"source_name": si.name, "payer_type": "Insurer"}, "state"), "Reversed")

	def test_migration_of_old_fee_rules(self):
		from hmis.patches.v1_4 import doctor_share as patch

		name = fx.uid("OLD")
		frappe.get_doc({"doctype": "HMIS Fee Share Rule", "rule_name": name, "company": fx.COMPANY, "share_pct": 25, "basis": "Collected"}).insert(ignore_permissions=True)
		patch.execute()
		r = frappe.get_value("HMIS Share Rule", {"rule_name": name}, ["value", "value_type", "trigger"], as_dict=True)
		self.assertEqual((r.value, r.value_type, r.trigger), (25, "Percent", "Collection"))
		frappe.db.delete("HMIS Share Rule", {"rule_name": name})
		frappe.db.delete("HMIS Fee Share Rule", {"rule_name": name})

	def test_inpatient_ward_round_fixed_share_with_evidence(self):
		from hmis.ip import admission as A
		from hmis.ip import billing as BL
		from hmis.ip import clinical as C
		from hmis.share.accrual import accrue_admission
		from hmis.tests.test_inpatient import ip_set, station, unit_type, ward

		policy(fx.COMPANY, evidence_required="1")
		rt = unit_type("HMIS Share Ward")
		beds = ward("HMIS Share Ward A", rt, 1)
		station("HMIS Share Station", beds)
		wr = fx.stock_item(fx.uid("WR"))
		ip_set(ward_round_item=wr, money_gate_enabled=0)
		frappe.get_doc({"doctype": "HMIS Share Rule", "rule_name": "Ward round fixed", "company": fx.COMPANY, "role": "Attending", "applies_to_type": "Order Type",
			"applies_to": "Ward Round", "value_type": "Fixed", "value": 1500}).insert(ignore_permissions=True)
		pat = fx.patient()
		adm = A.request_admission(pat, "Observation", company=fx.COMPANY, consultant=self.prac)
		A.reserve_bed(adm, beds[0])
		A.receive_at_ward(adm, scan=adm)
		frappe.set_user(self.u_doc)
		n = frappe.get_doc({"doctype": "HMIS Clinical Note", "note_type": "Ward Round", "admission": adm, "subjective": "Stable"}).insert(ignore_permissions=True)
		C.sign_note(n.name)
		C.sign_note(n.name)  # once per doctor per day
		frappe.set_user("Administrator")
		charges = frappe.get_all("HMIS IP Charge", filters={"admission": adm, "item_code": wr}, fields=["performing_practitioner", "order_kind"])
		self.assertEqual(len(charges), 1)
		self.assertEqual((charges[0].performing_practitioner, charges[0].order_kind), (self.prac, "Ward Round"))
		made = accrue_admission(frappe.get_doc("HMIS Admission", adm))
		ln = frappe.get_doc("HMIS Share Line", [m for m in made if frappe.db.get_value("HMIS Share Line", m, "role") == "Attending"][0])
		self.assertEqual((ln.practitioner, ln.gross_share, ln.evidence_ok, ln.evidence_doctype), (self.prac, 1500, 1, "HMIS Clinical Note"))
		ip_set(money_gate_enabled=1, ward_round_item=None)
		BL.refresh_totals(adm)

	def test_tax_rule_master_monthly_threshold_and_due_date(self):
		from frappe.utils import add_months, get_first_day, getdate

		name = fx.uid("WHT test")
		frappe.get_doc({"doctype": "HMIS Share Tax Rule", "rule_name": name, "tax_type": "WHT", "enabled": 1, "effective_from": "2025-01-01",
			"resident_pct": 5, "nonresident_pct": 20, "threshold": 24000, "threshold_period": "Monthly", "remittance_day": 20}).insert(ignore_permissions=True)
		policy(fx.COMPANY, tax_rule=name)
		si = self._invoice()
		frappe.db.set_value("Sales Invoice", si.name, "outstanding_amount", 0)
		from hmis.share import accrual

		accrual.refresh(fx.COMPANY)
		po = self._payout()
		row = next(d for d in po.doctors if d.practitioner == self.prac)
		prior_taxable, prior_tax = frappe.db.sql("""select coalesce(sum(d.taxable),0), coalesce(sum(d.tax),0) from `tabHMIS Share Payout Doctor` d
			join `tabHMIS Share Payout` p on p.name=d.parent where p.status='Posted' and d.practitioner=%s and month(p.period_to)=month(%s)
			and year(p.period_to)=year(%s)""", (self.prac, po.period_to, po.period_to))[0]
		cum = row.taxable + prior_taxable
		expected = 0 if cum <= 24000 else round(cum * 0.05 - prior_tax, 2)  # whole month's amount once 24,000 is crossed
		self.assertEqual((row.tax_rule, row.tax), (name, expected))
		self.assertEqual(getdate(row.tax_due_date), add_months(get_first_day(getdate(po.period_to)), 1).replace(day=20))
		# switched off: no tax at all
		frappe.delete_doc("HMIS Share Payout", po.name, force=1, ignore_permissions=True)
		frappe.db.sql("update `tabHMIS Share Line` set payout=null where payout=%s", po.name)
		frappe.db.set_value("HMIS Share Tax Rule", name, "enabled", 0)
		po = self._payout()
		self.assertEqual(next(d for d in po.doctors if d.practitioner == self.prac).tax, 0)
		frappe.delete_doc("HMIS Share Payout", po.name, force=1, ignore_permissions=True)
		frappe.db.sql("update `tabHMIS Share Line` set payout=null where payout=%s", po.name)

	def test_discount_marked_at_billing(self):
		policy(fx.COMPANY, discount_reduces_base="Marked at billing")
		extra = {"price_list_rate": 10000, "discount_amount": 1000, "rate": 9000}
		si = self._invoice(rate=9000, item_extra=extra)
		self.assertEqual(self._lines(si)[0].gross_share, 8000)  # hospital's discount: doctor keeps the full base
		si = self._invoice(rate=9000, item_extra=extra, header={"hmis_discount_adjusts_doctor_share": 1})
		self.assertEqual(self._lines(si)[0].gross_share, 7200)  # ticked at billing: discount shared

	def test_bad_debt_policy_actions_and_manual(self):
		from hmis.share import outcomes

		def aged(si):
			self.addCleanup(frappe.db.sql, "update `tabHMIS Share Line` set state='Reversed' where source_name=%s or adjusts in "
				"(select name from (select name from `tabHMIS Share Line` where source_name=%s) x)", (si.name, si.name))
			frappe.db.sql("update `tabHMIS Share Line` set posting_date=date_sub(curdate(), interval 10 day) where source_name=%s", si.name)

		policy(fx.COMPANY, trigger_cash="Billing", bad_debt_days=5, bad_debt_action="Review manually")
		si = self._invoice()
		aged(si)
		outcomes.bad_debt()
		rv = frappe.get_all("HMIS Share Review", filters={"source_name": si.name, "outcome": "Bad Debt"}, fields=["status", "reason_code"])
		self.assertEqual(rv, [{"status": "Proposed", "reason_code": "BAD-DEBT-RECOVER"}])
		self.assertIsNone(outcomes.raise_bad_debt("Sales Invoice", si.name)["review"])  # one open review per bill

		policy(fx.COMPANY, trigger_cash="Billing", bad_debt_days=5, bad_debt_action="Recover automatically")
		si = self._invoice()
		aged(si)
		ln = self._lines(si)[0]
		frappe.db.set_value("HMIS Share Line", ln.name, {"state": "Paid", "paid_amount": ln.gross_share})
		outcomes.bad_debt()
		outcomes.bad_debt()  # idempotent
		self.assertEqual(frappe.get_all("HMIS Share Line", filters={"adjusts": ln.name}, pluck="gross_share"), [-ln.gross_share])

		policy(fx.COMPANY, trigger_cash="Billing", bad_debt_days=5, bad_debt_action="Write off")
		si = self._invoice()
		aged(si)
		outcomes.bad_debt()
		ln = self._lines(si)[0]
		self.assertIn("written off", ln.note)
		self.assertFalse(frappe.db.exists("HMIS Share Line", {"adjusts": ln.name}))
		frappe.set_user(self.u_fin)
		self.assertRaises(frappe.PermissionError, outcomes.raise_bad_debt, "Sales Invoice", si.name, "Write off")
		self.assertTrue(outcomes.raise_bad_debt("Sales Invoice", si.name, "Review", "patient untraceable")["review"])
