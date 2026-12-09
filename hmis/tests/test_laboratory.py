"""HMIS lab workflow (spec rev 3): requests -> samples (own series) -> reception -> lab tests (own series)."""

import re

import frappe
from frappe.utils import add_to_date, now_datetime, nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


def _template(name, specimen, container, outsourced=0, dept=None):
	if frappe.db.exists("Lab Test Template", name):
		frappe.db.set_value("Lab Test Template", name, {"hmis_specimen_type": specimen, "hmis_container": container, "hmis_outsourced": outsourced,
			"hmis_verify_levels": "1"})
		return name
	grp = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
	if not frappe.db.exists("Lab Test UOM", "g/dL"):
		frappe.get_doc({"doctype": "Lab Test UOM", "lab_test_uom": "g/dL", "uom_description": "grams per decilitre"}).insert(ignore_permissions=True)
	t = frappe.get_doc({"doctype": "Lab Test Template", "lab_test_name": name, "lab_test_code": name, "lab_test_group": grp, "department": dept,
		"lab_test_template_type": "Single", "is_billable": 1, "lab_test_rate": 500, "lab_test_uom": "g/dL", "lab_test_normal_range": "10-15",
		"hmis_specimen_type": specimen, "hmis_container": container, "hmis_outsourced": outsourced, "hmis_verify_levels": "1"})
	t.insert(ignore_permissions=True)
	return t.name


class TestLaboratory(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from hmis.lab.seed import seed

		seed()
		fx.company()
		frappe.db.set_value("Company", fx.COMPANY, "hmis_lab_branch_code", "TST")
		cls.dept = fx.department("Laboratory Section")
		s = frappe.get_single("HMIS Lab Settings")
		s.update({"enabled": 1, "sample_number_mode": "Default", "lab_test_prefix": "LT-", "lab_test_date_format": "YYMMDD", "lab_test_seq_len": 5,
			"skip_proceed_to_result": 0, "default_verify_levels": "1", "amend_cosign_role": "HMIS Medical Superintendent"})
		s.flags.ignore_permissions = True
		s.save()
		cls.cbc = _template("T-CBC", "Whole Blood", "EDTA", dept=cls.dept)
		cls.hba1c = _template("T-HBA1C", "Whole Blood", "EDTA", dept=cls.dept)
		cls.urea = _template("T-UREA", "Serum", "SST", dept=cls.dept)
		cls.vitd = _template("T-VITD", "Serum", "SST", outsourced=1, dept=cls.dept)
		for cp, kind in (("TST OP Counter", "OP Counter"), ("TST Ward A", "IPD Ward")):
			if not frappe.db.exists("HMIS Collection Point", cp):
				frappe.get_doc({"doctype": "HMIS Collection Point", "collection_point": cp, "company": fx.COMPANY, "kind": kind}).insert(ignore_permissions=True)
		if not frappe.db.exists("HMIS External Lab", "TST Reference Lab"):
			frappe.get_doc({"doctype": "HMIS External Lab", "external_lab": "TST Reference Lab"}).insert(ignore_permissions=True)

	def _reqs(self, templates, patient=None, order="ORD-1", admission=None):
		from hmis.lab.requests import _make

		patient = patient or fx.patient()
		return patient, [_make(t, patient, fx.COMPANY, order_doctype="Patient", order_name=patient, admission=admission) for t in templates]

	def _generate(self, reqs, cp="TST OP Counter"):
		from hmis.lab.collection import generate

		return generate(reqs, cp)

	def _receive(self, reqs):
		from hmis.lab.collection import collect, dispatch, generate
		from hmis.lab.reception import receive

		samples = generate(reqs, "TST OP Counter")
		collect(samples)
		dispatch(reqs, 0)
		for s in samples:
			receive(s)
		return [frappe.db.get_value("HMIS Lab Request", r, "lab_test") for r in reqs], samples

	def test_grouping_and_sample_number(self):
		_p, reqs = self._reqs([self.cbc, self.hba1c, self.urea])
		samples = self._generate(reqs)
		self.assertEqual(len(samples), 2)  # EDTA pair + SST
		today = nowdate().replace("-", "")
		for s in samples:
			self.assertRegex(s, rf"^TST{today}S\d{{5}}$")
		by_req = {r: frappe.db.get_value("HMIS Lab Request", r, "sample") for r in reqs}
		self.assertEqual(by_req[reqs[0]], by_req[reqs[1]])
		self.assertNotEqual(by_req[reqs[0]], by_req[reqs[2]])
		# a later test of the same order and tube joins the labelled sample
		from hmis.lab.requests import _make

		extra = _make(self.cbc, _p, fx.COMPANY, order_doctype="Patient", order_name=_p)
		self.assertEqual(self._generate([extra]), [by_req[reqs[0]]])
		self.assertTrue(frappe.db.exists("HMIS Lab Event", {"event": "SAMPLE_GENERATED", "sample": by_req[reqs[2]]}))

	def test_missing_specimen_blocks_number(self):
		t = _template("T-NOSPEC", "Serum", "SST", dept=self.dept)
		_p, reqs = self._reqs([t])
		frappe.db.set_value("Lab Test Template", t, {"hmis_specimen_type": None, "hmis_container": None})
		frappe.clear_cache(doctype="Lab Test Template")
		self.assertRaises(frappe.ValidationError, self._generate, reqs)

	def test_receipt_creates_numbered_tests_and_bill_summary(self):
		from hmis.engine import lab as L
		from hmis.lab.tests import _statuses_for

		_p, reqs = self._reqs([self.cbc, self.urea])
		tests, _s = self._receive(reqs)
		for lt in tests:
			self.assertRegex(lt, r"^LT-\d{6}-\d{5}$")
			self.assertEqual(frappe.db.get_value("Lab Test", lt, "hmis_lab_status"), "Received")
		self.assertEqual(L.summary(_statuses_for({"patient": _p})), "2 tests: 2 received")

	def test_dispatch_outsourced_and_centre(self):
		from hmis.lab.collection import collect, dispatch, dispatch_default
		from hmis.lab.tests import mark_outsourced, outsourced_list

		_p, reqs = self._reqs([self.urea, self.vitd])
		samples = self._generate(reqs)
		self.assertEqual(len(samples), 1)
		collect(samples)
		self.assertFalse(dispatch_default(reqs))  # only one of two is outsourced in the master
		self.assertTrue(dispatch_default([reqs[1]]))
		dispatch([reqs[1]], 1)
		dispatch([reqs[0]], 0)  # same tube, other route; the sample number stays
		lt = frappe.db.get_value("HMIS Lab Request", reqs[1], "lab_test")
		self.assertEqual(frappe.db.get_value("Lab Test", lt, "hmis_lab_status"), "Outsourced: Pending")
		self.assertIn(lt, [x.name for x in outsourced_list()])
		self.assertRaises(frappe.ValidationError, mark_outsourced, [lt], None)
		res = mark_outsourced([lt], "TST Reference Lab", None, "urgent")
		self.assertEqual(res["done"], [lt])
		self.assertEqual(frappe.db.get_value("Lab Test", lt, "hmis_lab_status"), "Outsourced: Sent")
		self.assertEqual(frappe.db.get_value("HMIS Lab Sample", samples[0], "status"), "Dispatched")

	def test_reject_and_recollect_under_new_number(self):
		from hmis.lab.collection import collect, dispatch
		from hmis.lab.reception import reject

		_p, reqs = self._reqs([self.cbc])
		samples = self._generate(reqs)
		collect(samples)
		dispatch(reqs, 0)
		self.assertRaises(frappe.ValidationError, reject, samples[0], None)
		reject(samples[0], "Haemolysed")
		self.assertEqual(frappe.db.get_value("HMIS Lab Request", reqs[0], "status"), "Awaiting Recollection")
		again = self._generate(reqs)
		self.assertNotEqual(again[0], samples[0])
		self.assertEqual(frappe.db.get_value("HMIS Lab Sample", again[0], "recollection_of"), samples[0])
		self.assertEqual(frappe.db.get_value("HMIS Lab Sample", samples[0], "recollected_as"), again[0])

	def test_ward_collection_needs_matching_patient_and_handover(self):
		from hmis.lab.collection import collect, hand_over, issue_to_ward
		from hmis.lab.reception import receive_handover

		p1, r1 = self._reqs([self.cbc], admission=None)
		p2, r2 = self._reqs([self.urea])
		s1 = self._generate(r1, "TST Ward A")
		s2 = self._generate(r2, "TST Ward A")
		issue_to_ward(s1 + s2)
		self.assertRaises(frappe.ValidationError, collect, s1, None, p2)  # wrong wristband
		collect(s1, str(add_to_date(now_datetime(), minutes=-20)), p1)
		collect(s2, None, p2)
		ho = hand_over(s1 + s2, "porter")
		res = receive_handover(ho, [s1[0]])
		self.assertEqual(res["missing"], s2)
		self.assertEqual(frappe.db.get_value("HMIS Sample Handover", ho, "status"), "Partly Received")
		self.assertEqual(frappe.db.get_value("HMIS Lab Sample", s1[0], "status"), "Received")

	def test_results_verify_release_amend(self):
		from hmis.lab import tests as T

		_p, reqs = self._reqs([self.cbc])
		(lt,), _s = self._receive(reqs)
		doc = frappe.get_doc("Lab Test", lt)
		self.assertTrue(doc.normal_test_items)
		doc.normal_test_items[0].result_value = "12"
		self.assertRaises(frappe.ValidationError, doc.save)  # not loaded to a run yet (LAB-007 off)
		self.assertEqual(T.load([lt], "")["done"], [lt])
		doc = frappe.get_doc("Lab Test", lt)
		doc.normal_test_items[0].result_value = "12"
		doc.save()
		self.assertEqual(frappe.db.get_value("Lab Test", lt, "hmis_lab_status"), "Result Entered")
		stale = {lt: "2000-01-01 00:00:00"}
		self.assertIn(lt, T.verify([lt], seen=stale)["skipped"])  # LAB-009: screen is not the saved state
		self.assertIn(lt, T.release([lt])["skipped"])  # needs verification first
		self.assertEqual(T.verify([lt])["done"], [lt])
		self.assertEqual(T.release([lt])["done"], [lt])
		doc = frappe.get_doc("Lab Test", lt)
		self.assertEqual((doc.docstatus, doc.hmis_lab_status), (1, "Released"))
		doc.normal_test_items[0].result_value = "13"
		self.assertRaises(frappe.ValidationError, doc.save)  # released: only through Amend
		self.assertRaises(frappe.ValidationError, T.amend, [lt], " ")
		T.amend([lt], "Transcription error corrected")
		doc = frappe.get_doc("Lab Test", lt)
		self.assertEqual((doc.hmis_lab_status, doc.hmis_version), ("Amending", 2))
		doc.normal_test_items[0].result_value = "13"
		doc.save()
		self.assertEqual(T.verify([lt])["done"], [lt])
		T.release([lt])  # Administrator co-signs
		versions = frappe.get_all("HMIS Lab Result Version", filters={"lab_test": lt}, fields=["version", "status", "addendum"], order_by="version")
		self.assertEqual([(v.version, v.status) for v in versions], [(1, "Superseded"), (2, "Released")])
		html = T.report_html([lt])
		self.assertIn("Amended report", html)
		self.assertIn("13", html)

	def test_amended_release_needs_cosign(self):
		from hmis.lab import tests as T

		_p, reqs = self._reqs([self.urea])
		(lt,), _s = self._receive(reqs)
		T.load([lt])
		d = frappe.get_doc("Lab Test", lt)
		d.normal_test_items[0].result_value = "5"
		d.save()
		T.verify([lt])
		T.release([lt])
		T.amend([lt], "Wrong sample")
		d = frappe.get_doc("Lab Test", lt)
		d.normal_test_items[0].result_value = "6"
		d.save()
		T.verify([lt])
		user = fx.user(roles=("HMIS Pathologist",))
		frappe.set_user(user)
		try:
			self.assertRaises(frappe.ValidationError, T.release, [lt])
		finally:
			frappe.set_user("Administrator")

	def test_cancel_request_only_before_result(self):
		from hmis.lab.requests import cancel_request

		_p, reqs = self._reqs([self.cbc, self.urea])
		tests, _s = self._receive(reqs)
		self.assertTrue(cancel_request(reqs[0], "line refunded"))
		self.assertEqual(frappe.db.get_value("Lab Test", tests[0], "hmis_lab_status"), "Cancelled")
		self.assertEqual(frappe.db.get_value("Lab Test", tests[1], "hmis_lab_status"), "Received")  # the other test goes on

	def test_settings_refuse_format_an_analyser_cannot_read(self):
		name = "TST Old Analyser"
		if not frappe.db.exists("HMIS Analyser", name):
			frappe.get_doc({"doctype": "HMIS Analyser", "analyser": name, "company": fx.COMPANY, "interface": "ASTM", "max_sample_id_length": 14}).insert(ignore_permissions=True)
		try:
			s = frappe.get_single("HMIS Lab Settings")
			self.assertRaises(frappe.ValidationError, s.save)  # default gives 17 characters
			s.reload()
			s.update({"sample_number_mode": "Custom", "include_branch": 1, "date_format": "YYMMDD", "letter": "", "seq_len": 5})
			s.save()  # 14 characters fits
			self.assertTrue(re.match(r"^[A-Z]+\d{11}$", s.sample_preview))
		finally:
			frappe.delete_doc("HMIS Analyser", name, force=1, ignore_permissions=True)
			s = frappe.get_single("HMIS Lab Settings")
			s.sample_number_mode = "Default"
			s.save()

	def test_bill_creates_requests_and_cancel_cancels_them(self):
		from hmis.lab.tests import bill_summary

		pat = fx.patient()
		item = frappe.db.get_value("Lab Test Template", self.cbc, "item")
		si = frappe.new_doc("Sales Invoice")
		si.update({"customer": frappe.db.get_value("Patient", pat, "customer"), "company": fx.COMPANY, "patient": pat, "update_stock": 0})
		si.append("items", {"item_code": item, "qty": 1, "rate": 500})
		si.set_missing_values()
		si.insert(ignore_permissions=True)
		si.submit()
		reqs = frappe.get_all("HMIS Lab Request", filters={"bill": si.name}, fields=["name", "status", "specimen_type", "container"])
		self.assertEqual(len(reqs), 1)
		self.assertEqual((reqs[0].specimen_type, reqs[0].container), ("Whole Blood", "EDTA"))
		self.assertEqual(bill_summary(si.name), "1 test: 1 awaiting sample")
		si.reload()
		si.cancel()
		self.assertEqual(frappe.db.get_value("HMIS Lab Request", reqs[0].name, "status"), "Cancelled")

	def test_setup_helper_sets_branch_code_and_points(self):
		from hmis.lab.importer import setup_lab

		out = setup_lab(fx.COMPANY, "tst", "TST Counter 2", "")
		self.assertEqual(out["branch_code"], "TST")
		self.assertTrue(frappe.db.exists("HMIS Collection Point", "TST Counter 2"))
		self.assertRaises(frappe.ValidationError, setup_lab, fx.COMPANY, "TOO-LONG-CODE")
