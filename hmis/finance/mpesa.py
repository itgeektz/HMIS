"""M-Pesa (Safaricom Daraja): STK push to the patient's phone for deposits, consultation fees and bills, and B2C
payouts for refunds. A payment is posted only when M-Pesa confirms it on the callback (idempotent).

Callback URLs carry a secret token and are shown in HMIS Finance Settings. In dry-run mode no request leaves the
server and the confirmation is simulated at once, so the whole flow can be tested.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, get_url, now_datetime

from hmis.engine import finance as F
from hmis.finance import common as C

BASE = {"Sandbox": "https://sandbox.safaricom.co.ke", "Production": "https://api.safaricom.co.ke"}


def _log(recipient, message, status, ref=None, error=None):
	frappe.get_doc({"doctype": "HMIS Communication Log", "channel": "M-Pesa", "recipient": recipient or "", "message": message[:5000], "status": status,
		"error": (error or "")[:500], "reference_doctype": ref[0] if ref else None, "reference_name": ref[1] if ref else None}).insert(ignore_permissions=True)


def ensure_urls(doc=None):
	"""HMIS Finance Settings validate: a callback token and the URLs to register with Safaricom and Meta."""
	s = doc or frappe.get_single("HMIS Finance Settings")
	if not s.mpesa_callback_token:
		s.mpesa_callback_token = frappe.generate_hash(length=24)
	base = get_url()
	s.mpesa_callback_url = f"{base}/api/method/hmis.finance.mpesa.callback?token={s.mpesa_callback_token}"
	s.wa_webhook_url = f"{base}/api/method/hmis.finance.whatsapp.webhook"
	if not s.wa_verify_token:
		s.wa_verify_token = frappe.generate_hash(length=16)


def _token():
	s = C.settings()
	key = f"hmis_mpesa_token_{s.mpesa_environment}"
	tok = frappe.cache().get_value(key)
	if tok:
		return tok
	import requests

	r = requests.get(BASE[s.mpesa_environment or "Sandbox"] + "/oauth/v1/generate?grant_type=client_credentials",
		auth=(s.mpesa_consumer_key, C.secret("mpesa_consumer_secret")), timeout=20)
	r.raise_for_status()
	tok = r.json()["access_token"]
	frappe.cache().set_value(key, tok, expires_in_sec=3300)
	return tok


def _call(path, payload):
	import requests

	s = C.settings()
	r = requests.post(BASE[s.mpesa_environment or "Sandbox"] + path, json=payload, headers={"Authorization": f"Bearer {_token()}"}, timeout=30)
	data = r.json() if r.content else {}
	if r.status_code >= 300 or str(data.get("ResponseCode", "0")) != "0":
		raise Exception(data.get("errorMessage") or data.get("ResponseDescription") or r.text[:300])
	return data


# --------------------------------------------------------------------------- STK push


@frappe.whitelist(methods=["POST"])
def request_payment(patient, amount, purpose, phone=None, company=None, admission=None, visit=None, sales_invoice=None):
	"""Send an STK push to the patient's phone; the money is posted when M-Pesa confirms."""
	C.need(C.CASH_ROLES + ("HMIS Nurse",), _("request M-Pesa payments"))
	s = C.settings()
	if not cint(s.mpesa_enabled):
		frappe.throw(_("M-Pesa is switched off in HMIS Finance Settings"))
	phone = C.guard(F.normalise_msisdn, phone or frappe.db.get_value("Patient", patient, "mobile"))
	company = company or (frappe.db.get_value("HMIS Admission", admission, "company") if admission else None) or (
		frappe.db.get_value("Patient Visit", visit, "company") if visit else None) or (
		frappe.db.get_value("Sales Invoice", sales_invoice, "company") if sales_invoice else None) or frappe.defaults.get_user_default("Company")
	pr = frappe.get_doc({"doctype": "HMIS Payment Request", "patient": patient, "company": company, "purpose": purpose, "amount": flt(amount), "phone": phone,
		"admission": admission, "visit": visit, "sales_invoice": sales_invoice, "requested_by": C.actor(), "status": "Draft",
		"cashier_shift": C.open_shift(C.actor(), company)})
	pr.insert(ignore_permissions=True)
	ensure_urls(s) if not s.mpesa_callback_url else None
	ts = now_datetime().strftime("%Y%m%d%H%M%S")
	shortcode = s.mpesa_shortcode or "174379"
	payload = C.guard(F.stk_payload, shortcode, C.secret("mpesa_passkey") or "dry", ts, amount, phone, s.mpesa_callback_url or get_url(), pr.name,
		f"{purpose} {patient}", s.mpesa_transaction_type or "CustomerPayBillOnline", s.mpesa_till_number or None)
	if cint(s.mpesa_dry_run):
		data = {"CheckoutRequestID": "ws_CO_dry_" + frappe.generate_hash(length=10), "MerchantRequestID": "dry-" + frappe.generate_hash(length=8)}
		_log(phone, json.dumps({k: v for k, v in payload.items() if k != "Password"}), "Dry Run", ("HMIS Payment Request", pr.name))
	else:
		try:
			data = _call("/mpesa/stkpush/v1/processrequest", payload)
			_log(phone, json.dumps({k: v for k, v in payload.items() if k != "Password"}), "Sent", ("HMIS Payment Request", pr.name))
		except Exception as e:
			pr.db_set({"status": "Failed", "result_desc": str(e)[:500]})
			_log(phone, "STK push", "Failed", ("HMIS Payment Request", pr.name), str(e))
			frappe.throw(_("M-Pesa did not accept the request: {0}").format(e))
	pr.db_set({"status": "Sent", "checkout_request_id": data["CheckoutRequestID"], "merchant_request_id": data.get("MerchantRequestID")})
	if cint(s.whatsapp_enabled) and cint(s.wa_send_payment_requests):
		from hmis.finance import whatsapp

		whatsapp.send_text(phone, _("A payment request of {0} for {1} has been sent to your phone. Enter your M-Pesa PIN to pay.").format(
			frappe.format_value(amount, {"fieldtype": "Currency"}), purpose), ("HMIS Payment Request", pr.name))
	if cint(s.mpesa_dry_run):
		C.as_system(simulate, pr.name)
	return pr.name


def simulate(payment_request, success=1):
	"""Dry run: behave as if M-Pesa called back."""
	pr = frappe.get_doc("HMIS Payment Request", payment_request)
	item = [{"Name": "Amount", "Value": flt(pr.amount)}, {"Name": "MpesaReceiptNumber", "Value": "DRY" + frappe.generate_hash(length=7).upper()},
		{"Name": "PhoneNumber", "Value": pr.phone}]
	body = {"Body": {"stkCallback": {"MerchantRequestID": pr.merchant_request_id, "CheckoutRequestID": pr.checkout_request_id,
		"ResultCode": 0 if cint(success) else 1032, "ResultDesc": "Simulated" if cint(success) else "Request cancelled by user",
		"CallbackMetadata": {"Item": item} if cint(success) else {}}}}
	return process_stk(body)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def callback(token=None):
	from werkzeug.wrappers import Response

	s = C.settings()
	if not token or token != s.mpesa_callback_token:
		return Response(json.dumps({"ResultCode": 1, "ResultDesc": "Rejected"}), status=403, mimetype="application/json")
	body = json.loads(frappe.request.get_data() or b"{}")
	frappe.set_user("Administrator")
	try:
		if "Result" in body:
			process_b2c(body)
		else:
			process_stk(body)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error(frappe.get_traceback(), "HMIS M-Pesa callback")
	return Response(json.dumps({"ResultCode": 0, "ResultDesc": "Accepted"}), mimetype="application/json")


def process_stk(body):
	res = C.guard(F.parse_stk_callback, body)
	name = frappe.db.get_value("HMIS Payment Request", {"checkout_request_id": res.checkout_request_id})
	if not name:
		_log(res.phone, json.dumps(body)[:2000], "Failed", error="Unknown CheckoutRequestID")
		return None
	pr = frappe.get_doc("HMIS Payment Request", name)
	if pr.status == "Paid":  # M-Pesa can call more than once
		return pr.status
	_log(res.phone, json.dumps(body)[:2000], "Sent", ("HMIS Payment Request", pr.name))
	if not res.ok:
		pr.db_set({"status": "Cancelled" if res.result_code == 1032 else "Failed", "result_desc": res.result_desc})
		return pr.status
	pr.db_set({"status": "Paid", "mpesa_receipt": res.receipt, "paid_amount": float(res.amount), "result_desc": res.result_desc})
	frappe.flags.hmis_actor = pr.requested_by or "Administrator"
	try:
		pr.reload()
		C.as_system(post_payment, pr, res)
	finally:
		frappe.flags.hmis_actor = None
	return "Paid"


def post_payment(pr, res):
	"""Book a confirmed M-Pesa payment where it belongs."""
	mop = C.settings().mpesa_mode_of_payment or "M-Pesa"
	amount = float(res.amount) or flt(pr.amount)
	links = {"hmis_patient": pr.patient, "hmis_admission": pr.admission, "hmis_payment_request": pr.name}
	if pr.purpose == "Deposit" and pr.admission:
		d = frappe.get_doc({"doctype": "HMIS Deposit", "deposit_type": "Deposit", "patient": pr.patient, "admission": pr.admission, "company": pr.company,
			"visit": frappe.db.get_value("HMIS Admission", pr.admission, "visit"), "amount": amount, "mode_of_payment": mop, "reference_no": res.receipt,
			"payment_request": pr.name})
		d.insert(ignore_permissions=True)
		d.submit()
		pr.db_set({"deposit": d.name, "payment_entry": frappe.db.get_value("HMIS Deposit", d.name, "payment_entry")})
	elif pr.purpose == "OPD Fee" and pr.visit:
		from hmis.api import opd

		v = frappe.get_doc("Patient Visit", pr.visit)
		if v.consultation_invoice:
			pe = C.pay_invoice(v.consultation_invoice, mop, amount, res.receipt, links)
		else:
			opd.bill_consultation(pr.visit, pay=1, mode_of_payment=mop, reference_no=res.receipt)
			pe = frappe.db.get_value("Payment Entry Reference", {"reference_name": frappe.db.get_value("Patient Visit", pr.visit, "consultation_invoice"),
				"docstatus": 1}, "parent")
		frappe.db.set_value("Patient Visit", pr.visit, "consultation_fee_status", "Paid")
		pr.db_set("payment_entry", pe)
	elif pr.purpose == "Invoice" and pr.sales_invoice:
		pr.db_set("payment_entry", C.pay_invoice(pr.sales_invoice, mop, amount, res.receipt, links))
	else:
		pr.db_set("payment_entry", C.receive(pr.company, C.customer_for(pr.patient), amount, mop, reference_no=res.receipt, links=links,
			remarks=_("M-Pesa {0} ({1})").format(res.receipt, pr.name)))
	receipt_message(pr.patient, amount, res.receipt, ("HMIS Payment Request", pr.name))


def receipt_message(patient, amount, receipt, ref):
	s = C.settings()
	phone = frappe.db.get_value("Patient", patient, "mobile")
	if cint(s.whatsapp_enabled) and cint(s.wa_send_receipts) and phone:
		from hmis.finance import whatsapp

		whatsapp.send_text(phone, _("Received {0}, ref {1}. Thank you.").format(frappe.format_value(amount, {"fieldtype": "Currency"}), receipt), ref)


# --------------------------------------------------------------------------- B2C payouts


def b2c_payout(refund):
	"""Send an M-Pesa refund by B2C; the Payment Entry is made when the result comes back."""
	s = C.settings()
	phone = C.guard(F.normalise_msisdn, refund.phone)
	ensure_urls(s) if not s.mpesa_callback_url else None
	payload = C.guard(F.b2c_payload, s.b2c_initiator_name or "dry", C.secret("b2c_security_credential") or "dry", s.b2c_command or "BusinessPayment",
		refund.amount, s.b2c_shortcode or s.mpesa_shortcode or "600000", phone, f"Refund {refund.name}", s.mpesa_callback_url, s.mpesa_callback_url, refund.name)
	if cint(s.mpesa_dry_run):
		data = {"ConversationID": "AG_dry_" + frappe.generate_hash(length=10), "OriginatorConversationID": refund.name}
		_log(phone, json.dumps({k: v for k, v in payload.items() if k != "SecurityCredential"}), "Dry Run", ("HMIS Refund", refund.name))
	else:
		data = _call("/mpesa/b2c/v1/paymentrequest", payload)
		_log(phone, json.dumps({k: v for k, v in payload.items() if k != "SecurityCredential"}), "Sent", ("HMIS Refund", refund.name))
	refund.db_set({"status": "Processing", "mpesa_conversation_id": data.get("ConversationID")})
	if cint(s.mpesa_dry_run):
		process_b2c({"Result": {"ResultCode": 0, "ResultDesc": "Simulated", "ConversationID": data["ConversationID"],
			"OriginatorConversationID": refund.name, "TransactionID": "DRYB2C" + frappe.generate_hash(length=5).upper(),
			"ResultParameters": {"ResultParameter": [{"Key": "TransactionAmount", "Value": flt(refund.amount)}]}}})


def process_b2c(body):
	res = C.guard(F.parse_b2c_result, body)
	name = frappe.db.get_value("HMIS Refund", {"mpesa_conversation_id": res.conversation_id})
	if not name:
		_log("", json.dumps(body)[:2000], "Failed", error="Unknown ConversationID")
		return None
	r = frappe.get_doc("HMIS Refund", name)
	if r.status == "Paid":
		return "Paid"
	_log(r.phone, json.dumps(body)[:2000], "Sent", ("HMIS Refund", r.name))
	if not res.ok:
		r.db_set({"status": "Failed", "result_desc": res.result_desc})
		return "Failed"
	r.db_set({"mpesa_receipt": res.receipt, "result_desc": res.result_desc})
	r.reload()
	r.book_payment(reference_no=res.receipt)
	return "Paid"
