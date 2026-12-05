"""ERPNext integration: dispensing (incl. FEFO batches), claims & remittance, cost centers, reorder, report."""

import frappe
from frappe.utils import add_days, add_months, flt, nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


def bin_qty(item, wh):
	return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": wh}, "actual_qty"))


class TestOperations(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()
		fx.holiday_list()
		cls.dept = fx.department("HMIS Ops Medicine")
		cls.wh = fx.warehouse()
		cls.cc = frappe.db.get_value("Cost Center", {"company": fx.COMPANY, "is_group": 0})
		fx.company_settings(opd_cash_warehouse=cls.wh, opd_insurance_warehouse=cls.wh, ipd_warehouse=cls.wh,
			department_cost_centers=[{"medical_department": cls.dept, "cost_center": cls.cc}])
		fx.settings_set(require_icd11_on_submit=0, credential_check=0, auto_create_dispense=1, allow_partial_dispense=1, min_shelf_days=0)
		cls.u = fx.user()
		cls.prac = fx.practitioner(cls.u, cls.dept)

	def _encounter_with_drug(self, item, qty, **visit_kw):
		pat = visit_kw.pop("patient", None) or fx.patient()
		v = fx.visit(pat, self.prac, self.dept, **visit_kw)
		enc = fx.encounter(pat, self.prac, self.dept, hmis_visit=v)
		enc.append("drug_prescription", fx.drug_row(item, qty=qty))
		enc.save(ignore_permissions=True)
		return enc, v

	def test_encounter_creates_dispense_and_stock_moves(self):
		item = fx.stock_item()
		fx.receive(item, 20, self.wh)
		enc, _v = self._encounter_with_drug(item, 5)
		enc.submit()
		name = frappe.db.get_value("HMIS Dispense", {"encounter": enc.name})
		self.assertTrue(name)
		d = frappe.get_doc("HMIS Dispense", name)
		self.assertEqual(d.items[0].prescribed_qty, 5)
		self.assertEqual(d.cost_center, self.cc)
		d.submit()
		self.assertEqual(d.status, "Dispensed")
		self.assertEqual(bin_qty(item, self.wh), 15)
		se = frappe.get_doc("Stock Entry", d.stock_entry)
		self.assertEqual(se.items[0].cost_center, self.cc)
		from hmis.ops.dispense import make_return

		make_return(d.name, [{"item_code": item, "qty": 2}])
		self.assertEqual(bin_qty(item, self.wh), 17)
		self.assertEqual(frappe.db.get_value("HMIS Dispense", d.name, "status"), "Returned")

	def test_dispense_blocks_on_shortage_and_partial(self):
		item = fx.stock_item()
		fx.receive(item, 3, self.wh)
		enc, _v = self._encounter_with_drug(item, 5)
		enc.submit()
		d = frappe.get_doc("HMIS Dispense", {"encounter": enc.name})
		with self.assertRaises(frappe.ValidationError):
			d.submit()  # 5 requested, 3 in stock
		d.reload()
		d.items[0].qty = 3
		d.save()
		d.submit()
		self.assertEqual(d.status, "Partly Dispensed")
		self.assertEqual(bin_qty(item, self.wh), 0)

	def test_fefo_batches(self):
		item = fx.uid("BATCHED")
		frappe.get_doc({"doctype": "Item", "item_code": item, "item_name": item, "item_group": frappe.db.get_value("Item Group", {"is_group": 0}), "stock_uom": "Nos", "is_stock_item": 1, "has_batch_no": 1, "has_expiry_date": 1, "shelf_life_in_days": 365}).insert(ignore_permissions=True)
		late, soon, expired = fx.batch(item, add_months(nowdate(), 12)), fx.batch(item, add_months(nowdate(), 2)), fx.batch(item, add_days(nowdate(), -3))
		try:
			fx.receive(item, 10, self.wh, batch_no=late)
			fx.receive(item, 4, self.wh, batch_no=soon)
		except frappe.ValidationError as e:
			self.skipTest(f"batch receipt rules on this version: {e}")
		enc, _v = self._encounter_with_drug(item, 6)
		enc.submit()
		d = frappe.get_doc("HMIS Dispense", {"encounter": enc.name})
		d.save()  # allocation happens on validate
		alloc = [(r.batch_no, r.qty) for r in d.items]
		self.assertEqual(alloc, [(soon, 4), (late, 2)])
		self.assertNotIn(expired, [r.batch_no for r in d.items])
		d.submit()
		self.assertEqual(d.status, "Dispensed")

	def test_split_invoice_carries_department_cost_center(self):
		from hmis.api.billing import make_split_invoices

		item = fx.stock_item()
		pl = frappe.db.get_value("Price List", {"selling": 1, "enabled": 1})
		frappe.get_doc({"doctype": "Item Price", "item_code": item, "price_list": pl, "price_list_rate": 500}).insert(ignore_permissions=True)
		enc, v = self._encounter_with_drug(item, 2)
		frappe.db.set_value("Patient Visit", v, "encounter", enc.name)
		out = make_split_invoices(v)
		si = frappe.get_doc("Sales Invoice", out["patient_invoice"])
		self.assertEqual({r.cost_center for r in si.items}, {self.cc})

	def _payer_invoice(self, amount=1000, plan=None):
		item = fx.stock_item()
		pat = fx.patient()
		plan = plan or fx.plan(mode="Exclusion")
		pol = fx.policy(pat, plan)
		payer = frappe.db.get_value("HMIS Payer Plan", plan, "payer")
		v = fx.visit(pat, self.prac, self.dept, payer_type="Insurance", policy_name=pol)
		si = frappe.new_doc("Sales Invoice")
		si.update({"customer": payer, "company": fx.COMPANY, "hmis_payer_role": "Payer", "hmis_patient": pat, "hmis_visit": v, "hmis_patient_policy": pol, "update_stock": 0})
		si.append("items", {"item_code": item, "qty": 1, "rate": amount})
		si.set_missing_values()
		si.insert(ignore_permissions=True)
		si.submit()
		return si, payer, plan

	def test_claim_batch_remittance_write_off_and_bill_patient(self):
		from hmis.ops.claims import get_invoices, record_remittance, submit_to_payer

		si1, payer, plan = self._payer_invoice(1000)
		si2, _p, _pl = self._payer_invoice(1000, plan)
		si3, _p, _pl = self._payer_invoice(1000, plan)
		cash = frappe.db.get_value("Account", {"company": fx.COMPANY, "account_type": "Cash", "is_group": 0})
		wo = frappe.db.get_value("Account", {"company": fx.COMPANY, "root_type": "Expense", "is_group": 0})
		fx.company_settings(claim_write_off_account=wo)
		batch = frappe.get_doc({"doctype": "HMIS Claim Batch", "company": fx.COMPANY, "payer": payer, "from_date": add_days(nowdate(), -1), "to_date": nowdate(), "paid_to": cash})
		batch.insert(ignore_permissions=True)
		self.assertEqual(get_invoices(batch.name), 3)
		submit_to_payer(batch.name, "INS-REF-1")
		batch.reload()
		self.assertEqual(batch.status, "Submitted")
		lines = {r.sales_invoice: r for r in batch.lines}
		lines[si1.name].paid_amount = 1000
		lines[si2.name].paid_amount = 700
		lines[si2.name].rejected_amount = 300
		lines[si2.name].rejection_reason = "Not covered by plan"  # Bill Patient
		lines[si3.name].rejected_amount = 1000
		lines[si3.name].rejection_reason = "Missing pre-authorisation"  # Write Off
		batch.remittance_reference = "EFT-778"
		batch.save(ignore_permissions=True)
		res = record_remittance(batch.name)
		self.assertTrue(res["payment_entry"])
		self.assertEqual(len(res["journal_entries"]), 2)
		for si in (si1, si2, si3):
			self.assertAlmostEqual(frappe.db.get_value("Sales Invoice", si.name, "outstanding_amount"), 0)
		batch.reload()
		self.assertEqual(batch.status, "Closed")
		# posting again books nothing new
		again = record_remittance(batch.name)
		self.assertFalse(again["payment_entry"])
		self.assertFalse(again["journal_entries"])

	def test_claim_overpayment_rejected(self):
		si, payer, _plan = self._payer_invoice(500)
		batch = frappe.get_doc({"doctype": "HMIS Claim Batch", "company": fx.COMPANY, "payer": payer, "from_date": nowdate(), "to_date": nowdate(),
			"lines": [{"sales_invoice": si.name, "claimed_amount": 500, "paid_amount": 400, "rejected_amount": 200}]})
		with self.assertRaises(frappe.ValidationError):
			batch.insert(ignore_permissions=True)

	def test_reorder_suggests_and_creates_material_request(self):
		from hmis.ops.procurement import make_material_request, suggestions

		item = fx.stock_item()
		fx.receive(item, 40, self.wh)
		enc, _v = self._encounter_with_drug(item, 30)
		enc.submit()
		frappe.get_doc("HMIS Dispense", {"encounter": enc.name}).submit()
		sug = [s for s in suggestions(fx.COMPANY, [self.wh]) if s.item_code == item]
		self.assertEqual(len(sug), 1)
		self.assertGreater(sug[0].qty, 0)
		mr = make_material_request(fx.COMPANY, [self.wh])
		self.assertIn(item, [r.item_code for r in frappe.get_doc("Material Request", mr).items])

	def test_revenue_report_runs(self):
		from hmis.operations.report.hmis_revenue_by_department.hmis_revenue_by_department import execute

		self._payer_invoice(800)
		cols, rows, _m, chart = execute({"company": fx.COMPANY, "from_date": add_days(nowdate(), -1), "to_date": nowdate()})
		self.assertTrue(cols)
		self.assertTrue(any(r.department == self.dept and r.payer_revenue >= 800 for r in rows))
