import frappe
from frappe.utils import now_datetime

from hmis import compat
from hmis.engine import tokens as T
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class TestTokenFlow(Base):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		fx.company()
		cls.sp = fx.service_point()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _issue_as_guest(self):
		from hmis.api.token import issue_token

		frappe.set_user("Guest")
		try:
			return issue_token(self.sp, mobile_no="+255700000001", provisional_name="Asha")
		finally:
			frappe.set_user("Administrator")

	def test_token_issued_before_registration(self):
		t = self._issue_as_guest()
		doc = frappe.get_doc("HMIS Queue Token", t["name"])
		self.assertEqual(doc.status, T.ISSUED)
		self.assertFalse(doc.patient)
		self.assertTrue(doc.token_number.startswith("OPD-"))
		self.assertTrue(doc.provisional_time)
		self.assertTrue(t["access_key"])

	def test_sequential_numbers_per_service_point(self):
		a, b = self._issue_as_guest(), self._issue_as_guest()
		na, nb = int(a["token_number"].split("-")[1]), int(b["token_number"].split("-")[1])
		self.assertEqual(nb, na + 1)

	def test_guest_cannot_attach_patient(self):
		from hmis.api.token import issue_token

		p = fx.patient()
		frappe.set_user("Guest")
		t = issue_token(self.sp, mobile_no="+255700000009", patient=p)
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.get_value("HMIS Queue Token", t["name"], "patient"))

	def test_geo_check_in_outside_rejected_inside_accepted(self):
		from hmis.api.token import check_in

		t = self._issue_as_guest()
		frappe.set_user("Guest")
		with self.assertRaises(frappe.ValidationError):
			check_in(t["name"], t["access_key"], latitude=-6.80, longitude=39.2083, accuracy=10)  # ~850 m away
		res = check_in(t["name"], t["access_key"], latitude=-6.7925, longitude=39.2083, accuracy=10)
		frappe.set_user("Administrator")
		self.assertEqual(res["status"], T.CHECKED_IN)
		doc = frappe.get_doc("HMIS Queue Token", t["name"])
		self.assertEqual(doc.checkin_method, "Geo")
		self.assertTrue(doc.checked_in_at)
		self.assertTrue(doc.queue_position >= 1)

	def test_wrong_access_key_rejected(self):
		from hmis.api.token import check_in

		t = self._issue_as_guest()
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			check_in(t["name"], "not-the-key", latitude=-6.7924, longitude=39.2083)

	def test_qr_check_in(self):
		from hmis.api.token import _qr_secret, check_in

		t = self._issue_as_guest()
		sp = frappe.get_doc("HMIS Service Point", self.sp)
		payload = T.sign_qr(_qr_secret(sp), sp.name, now_datetime())
		frappe.set_user("Guest")
		res = check_in(t["name"], t["access_key"], qr_payload=payload)
		frappe.set_user("Administrator")
		self.assertEqual(res["status"], T.CHECKED_IN)
		self.assertEqual(frappe.db.get_value("HMIS Queue Token", t["name"], "checkin_method"), "QR")

	def test_forged_qr_rejected(self):
		from hmis.api.token import check_in

		t = self._issue_as_guest()
		forged = T.sign_qr("guessed-secret", self.sp, now_datetime())
		frappe.set_user("Guest")
		with self.assertRaises(frappe.ValidationError):
			check_in(t["name"], t["access_key"], qr_payload=forged)

	def test_register_creates_patient_and_visit(self):
		from hmis.api.token import desk_check_in, register_patient

		t = self._issue_as_guest()
		desk_check_in(t["name"])
		res = register_patient(t["name"], patient_data={"first_name": "Asha", "sex": fx.gender("Female")})
		token = frappe.get_doc("HMIS Queue Token", t["name"])
		visit = frappe.get_doc("Patient Visit", res["visit"])
		self.assertEqual(token.patient, res["patient"])
		self.assertEqual(visit.queue_token, token.name)
		self.assertIn(visit.status, ("Awaiting Vitals", "Ready for Consultation"))
		self.assertIn(token.status, (T.AWAITING_VITALS, T.READY))

	def test_cannot_register_issued_token_twice(self):
		from hmis.api.token import register_patient

		t = self._issue_as_guest()
		register_patient(t["name"], patient=fx.patient())
		with self.assertRaises(Exception):
			register_patient(t["name"], patient=fx.patient())

	def test_invalid_transition_blocked_on_save(self):
		t = self._issue_as_guest()
		doc = frappe.get_doc("HMIS Queue Token", t["name"])
		doc.status = T.COMPLETED
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)

	def test_expire_stale_tokens(self):
		from hmis.api.token import expire_stale_tokens

		t = self._issue_as_guest()
		frappe.db.set_value("HMIS Queue Token", t["name"], "issued_at", "2000-01-01 08:00:00")
		expire_stale_tokens()
		self.assertEqual(frappe.db.get_value("HMIS Queue Token", t["name"], "status"), T.EXPIRED)
