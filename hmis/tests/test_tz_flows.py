"""Tanzania pack flows with the NHIF service mocked.

Runs only on a site where the Tanzania pack's fields are installed (HMIS Settings > Enable Tanzania
Pack); hms_tz's mandatory fields would break the rest of the suite on an ordinary test site.
Run with: bench --site <tz site> run-tests --module hmis.tests.test_tz_flows
"""

import json
from unittest import mock

import frappe
from frappe.utils import add_days, nowdate

from hmis import compat
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class _Resp:
	def __init__(self, data, status=200):
		self.text, self.status_code = json.dumps(data), status

	def raise_for_status(self):
		if self.status_code >= 400:
			raise Exception(f"HTTP {self.status_code}")


class TestTanzaniaFlows(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.get_meta("Patient").has_field("card_no"):
			raise __import__("unittest").SkipTest("Tanzania pack fields are not installed on this site")
		fx.company()
		frappe.db.set_value("Company", fx.COMPANY, "country", "Tanzania")
		frappe.db.set_single_value("HMIS Settings", "tanzania_pack", 1)
		if not frappe.db.exists("Company NHIF Settings", fx.COMPANY):
			frappe.get_doc({"doctype": "Company NHIF Settings", "company": fx.COMPANY, "username": "hmis", "password": "secret", "enable": 1,
				"nhifservice_url": "https://nhif.test", "claimsserver_url": "https://claims.test", "facility_code": "99999"}).insert(ignore_permissions=True)

	def test_token_and_card_verification(self):
		from hmis.nhif.api import patient as P

		token = _Resp({"token_type": "bearer", "access_token": "TOKEN-1", "expires_in": 86400})
		card = _Resp({"CardNo": "12345", "Remarks": "Active", "SchemeID": "SCH1", "SchemeName": "NHIF Scheme 1", "ProductCode": "PRD1",
			"ProductName": "NHIF Product 1", "FullName": "Asha Mushi"})
		with mock.patch("hmis.nhif.api.token.requests.request", return_value=token) as t, \
			mock.patch("hmis.nhif.api.patient.requests.get", return_value=card) as g, \
			mock.patch("hmis.nhif.api.patient.get_default_company", return_value=fx.COMPANY):
			frappe.db.set_value("Company NHIF Settings", fx.COMPANY, {"nhifservice_token": None, "nhifservice_expiry": None})
			frappe.clear_document_cache("Company NHIF Settings", fx.COMPANY)
			out = P.get_patient_info("12345")
		self.assertEqual(out["CardNo"], "12345")
		self.assertTrue(t.called and g.called)
		self.assertIn("Bearer TOKEN-1", g.call_args.kwargs["headers"]["Authorization"])
		self.assertTrue(frappe.db.exists("NHIF Scheme", "SCH1"))
		self.assertTrue(frappe.db.exists("NHIF Product", {"company": fx.COMPANY, "nhif_product_code": "PRD1"}))  # named code-company abbr
		self.assertTrue(frappe.db.exists("NHIF Response Log", {"request_type": "GetCardDetails"}))

	def test_patient_rules_run_through_the_gate(self):
		from hmis.nhif.api.healthcare_utils import remove_special_characters
		from hmis.tz import gate

		self.assertTrue(gate.applies(frappe._dict(company=fx.COMPANY)))
		self.assertEqual(remove_special_characters("0712-345 678"), "0712345678")
		doc = frappe._dict(dob=add_days(nowdate(), 1), card_no=None, mobile="0712345678", next_to_kin_mobile_no=None, name="x")
		doc.is_new = lambda: True
		with self.assertRaises(frappe.ValidationError):  # date of birth in the future (hms_tz rule)
			frappe.get_attr("hmis.tz.gate." + gate.name_for("hmis.nhif.api.patient.validate"))(doc, "validate")
