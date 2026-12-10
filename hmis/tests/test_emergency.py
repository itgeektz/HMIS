"""Emergency department end to end: registration opens a case, SATS triage and re-triage, targets on
the board, treatment and encounter, observation blocks, disposition to invoice or admission,
mass casualty, KPIs and role checks."""

import frappe
from frappe.utils import add_to_date, now_datetime

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


def er_set(**values):
	s = frappe.get_single("HMIS ER Settings")
	s.update(values)
	s.flags.ignore_permissions = True
	s.save()
	frappe.clear_document_cache("HMIS ER Settings", "HMIS ER Settings")


class TestEmergency(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from hmis.ip.seed import seed_all

		fx.company()
		seed_all()
		cls.dept = fx.department("HMIS ER Medicine")
		cls.u_doc = fx.user(roles=("Physician",))
		cls.u_nurse = fx.user(roles=("HMIS Nurse",))
		cls.u_desk = fx.user(roles=("HMIS Front Desk",))
		cls.doc = fx.practitioner(cls.u_doc, cls.dept)
		cls.obs_item = fx.stock_item(fx.uid("EROBS"))
		cls.fee_item = fx.stock_item(fx.uid("ERFEE"))
		cls.drug = fx.stock_item(fx.uid("ERDRUG"))

	def setUp(self):
		frappe.set_user("Administrator")
		er_set(triage_scale="SATS", door_to_triage_minutes=10, observation_max_hours=24, observation_block_hours=6, observation_item=self.obs_item,
			er_fee_item=self.fee_item, invoice_on_disposition=1)

	def tearDown(self):
		frappe.set_user("Administrator")

	def _arrive(self, **kw):
		er = frappe.get_doc(dict({"doctype": "HMIS Emergency Registration", "unknown_patient": 1, "sex": fx.gender("Male"), "approx_age": 40,
			"company": fx.COMPANY, "arrival_mode": "Walk-in"}, **kw)).insert(ignore_permissions=True)
		return frappe.get_doc("HMIS ER Case", {"registration": er.name})

	def test_registration_opens_case_and_door_level_counts_as_triage(self):
		c = self._arrive(triage_level="Red - Immediate", medico_legal=1, police_ob_number="OB/12/2026")
		self.assertEqual((c.status, c.triage_level, c.triage_rank, c.medico_legal), ("Triaged", "Red", 1, 1))
		self.assertTrue(c.visit and c.patient and c.triaged_on)
		self.assertEqual(len(c.triage_log), 1)

	def test_sats_triage_override_and_retriage(self):
		from hmis.er import case as C

		c = self._arrive()
		frappe.set_user(self.u_nurse)
		r = C.triage(c.name, mobility="Walking", rr=12, hr=80, sbp=120, temp=37, avpu="Alert")
		self.assertEqual((r["level"], r["tews"]), ("Green", 0))
		self.assertRaises(frappe.ValidationError, C.triage, c.name, mobility="Walking", rr=12, hr=80, sbp=120, temp=37, avpu="Alert", chosen="Orange")
		r = C.triage(c.name, mobility="Stretcher/immobile", rr=32, hr=135, sbp=68, temp=39.5, avpu="Pain", trauma=1)
		self.assertEqual(r["level"], "Red")
		c.reload()
		self.assertEqual((c.status, len(c.triage_log), c.tews), ("Triaged", 2, 16))
		frappe.set_user(self.u_desk)
		self.assertRaises(frappe.PermissionError, C.triage, c.name, chosen="Green", reason="x")

	def test_board_orders_by_urgency_and_flags_missed_targets(self):
		from hmis.er import case as C

		late = self._arrive()
		frappe.db.set_value("HMIS ER Case", late.name, "arrived_on", add_to_date(now_datetime(), minutes=-30))
		red = self._arrive(triage_level="Red - Immediate")
		green = self._arrive(triage_level="Green - Standard")
		cases = C.board(fx.COMPANY)["cases"]
		names = [x.name for x in cases]
		self.assertLess(names.index(late.name), names.index(red.name))  # untriaged first
		self.assertLess(names.index(red.name), names.index(green.name))
		row = next(x for x in cases if x.name == late.name)
		self.assertIn("not triaged within 10 min", row.alerts)
		red_row = next(x for x in cases if x.name == red.name)
		self.assertTrue(any("not seen by a doctor" in a for a in red_row.alerts))  # Red: 0 min target

	def test_treat_observe_and_discharge_to_invoice(self):
		from hmis.er import case as C

		c = self._arrive(triage_level="Yellow - Urgent")
		frappe.set_user(self.u_nurse)
		self.assertRaises(frappe.PermissionError, C.start_treatment, c.name, self.doc)
		frappe.set_user(self.u_doc)
		enc = C.start_treatment(c.name, self.doc)
		self.assertTrue(frappe.db.exists("Patient Encounter", enc))
		C.add_charge(c.name, self.drug, 2, 150)
		C.start_observation(c.name)
		frappe.db.set_value("HMIS ER Case", c.name, "observation_start", add_to_date(now_datetime(), hours=-7))
		er_set(observation_max_hours=6)
		frappe.set_user(self.u_doc)
		row = next(x for x in C.board(fx.COMPANY)["cases"] if x.name == c.name)
		self.assertTrue(any("observation over" in a for a in row.alerts))
		res = C.dispose(c.name, "Discharged", note="Stable")
		c.reload()
		self.assertEqual((c.status, c.disposition), ("Discharged", "Discharged"))
		obs = next(ch for ch in c.charges if ch.item_code == self.obs_item)
		self.assertEqual(obs.qty, 2)  # 7 h = two 6-hour blocks
		si = frappe.get_doc("Sales Invoice", res["invoice"])
		self.assertEqual(si.docstatus, 0)
		self.assertEqual({i.item_code for i in si.items}, {self.fee_item, self.drug, self.obs_item})
		self.assertTrue(all(ch.moved_to == si.name for ch in c.charges))
		self.assertRaises(frappe.ValidationError, C.dispose, c.name, "Admitted")  # already closed

	def test_admit_moves_charges_to_admission(self):
		from hmis.er import case as C

		c = self._arrive(triage_level="Orange - Very urgent")
		frappe.set_user(self.u_doc)
		C.start_treatment(c.name, self.doc)
		C.add_charge(c.name, self.drug, 1, 400)
		res = C.dispose(c.name, "Admitted", admission_reason="Pneumonia", medical_department=self.dept)
		frappe.set_user("Administrator")
		adm = frappe.get_doc("HMIS Admission", res["admission"])
		self.assertEqual((adm.admission_type, adm.patient), ("Emergency", c.patient))
		self.assertFalse(res["invoice"])
		posted = frappe.get_all("HMIS IP Charge", filters={"admission": adm.name}, pluck="item_code")
		self.assertTrue({self.fee_item, self.drug} <= set(posted))

	def test_disposition_rules(self):
		from hmis.er import case as C

		c = self._arrive(triage_level="Green - Standard")
		frappe.set_user(self.u_doc)
		self.assertRaises(frappe.ValidationError, C.dispose, c.name, "Discharged")  # no doctor yet
		frappe.set_user(self.u_nurse)
		self.assertRaises(frappe.ValidationError, C.dispose, c.name, "LAMA")  # unsigned
		C.dispose(c.name, "LAMA", lama_signed=1)
		self.assertEqual(frappe.db.get_value("HMIS ER Case", c.name, "status"), "LAMA")
		d = self._arrive(triage_level="Red - Immediate")
		frappe.set_user(self.u_doc)
		self.assertRaises(frappe.ValidationError, C.dispose, d.name, "Died", death_on=now_datetime())
		C.dispose(d.name, "Died", death_on=now_datetime(), cause_of_death="Polytrauma")

	def test_mass_casualty_and_kpis(self):
		from hmis.er import case as C

		batch = fx.uid("MCI")
		frappe.set_user(self.u_desk)
		out = C.mass_casualty(fx.COMPANY, 3, batch=batch)
		self.assertEqual(len(out["cases"]), 3)
		marks = frappe.get_all("HMIS Emergency Registration", filters={"name": ("in", [frappe.db.get_value("HMIS ER Case", x, "registration") for x in out["cases"]])},
			pluck="identifying_marks")
		self.assertEqual(sorted(marks), [f"{batch}-001", f"{batch}-002", f"{batch}-003"])
		self.assertEqual(frappe.db.count("HMIS ER Case", {"mci_batch": batch}), 3)
		k = C.kpis(fx.COMPANY)
		self.assertGreaterEqual(k["cases"], 3)
		self.assertIn("by_level", k)

	def test_known_patient_cannot_have_two_open_cases(self):
		from hmis.er import case as C

		pat = fx.patient(sex="Female")
		name = C.open_case(pat, fx.COMPANY, chief_complaint="Headache")
		self.assertEqual(frappe.db.get_value("HMIS ER Case", name, ["patient", "status"]), (pat, "Waiting Triage"))
		self.assertRaisesRegex(frappe.ValidationError, "already has an open ER case", C.open_case, pat, fx.COMPANY)
