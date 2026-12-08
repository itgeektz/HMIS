"""SMS / email / event messages with a sandbox dry-run, and one-time codes.

With *communication_dry_run* on (the default) nothing leaves the system: every
message is written to HMIS Communication Log with status "Dry Run".
"""

import hashlib
import secrets

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

from hmis.ip.settings import flag, ip, num


def _log(channel, recipient, subject, message, status, ref=None, error=None):
	frappe.get_doc({
		"doctype": "HMIS Communication Log", "channel": channel, "recipient": recipient, "subject": subject,
		"message": message, "status": status, "error": error,
		"reference_doctype": ref[0] if ref else None, "reference_name": ref[1] if ref else None,
	}).insert(ignore_permissions=True)


def dry_run():
	return flag("communication_dry_run")


def send_sms(numbers, message, ref=None):
	numbers = [n for n in (numbers if isinstance(numbers, (list, tuple)) else [numbers]) if n]
	for n in numbers:
		if dry_run():
			_log("SMS", n, None, message, "Dry Run", ref)
			continue
		try:
			from frappe.core.doctype.sms_settings.sms_settings import send_sms as _send

			_send([n], message, sender_name=ip().sms_sender_id or "")
			_log("SMS", n, None, message, "Sent", ref)
		except Exception as e:
			_log("SMS", n, None, message, "Failed", ref, str(e)[:500])


def send_email(recipients, subject, message, ref=None):
	recipients = [r for r in (recipients if isinstance(recipients, (list, tuple)) else [recipients]) if r]
	for r in recipients:
		if dry_run():
			_log("Email", r, subject, message, "Dry Run", ref)
			continue
		try:
			frappe.sendmail(recipients=[r], subject=subject, message=message, reference_doctype=ref[0] if ref else None,
				reference_name=ref[1] if ref else None, now=False)
			_log("Email", r, subject, message, "Sent", ref)
		except Exception as e:
			_log("Email", r, subject, message, "Failed", ref, str(e)[:500])


def event(name, message, users=None, ref=None):
	"""In-system event (realtime + log). Always delivered inside the system; logged as Dry Run in sandbox."""
	_log("Event", ",".join(users or []), name, message, "Dry Run" if dry_run() else "Sent", ref)
	for u in users or []:
		frappe.publish_realtime("hmis_event", {"event": name, "message": message, "ref": ref}, user=u)


def _hash(code, salt):
	return hashlib.sha256(f"{salt}:{code}".encode()).hexdigest()


def new_otp(doc):
	"""Store a 6-digit code's hash on doc (otp_hash/otp_expires) and return the code."""
	code = f"{secrets.randbelow(10**6):06d}"
	doc.db_set({"otp_hash": _hash(code, doc.name), "otp_expires": add_to_date(now_datetime(), minutes=int(num("otp_valid_minutes", 15)))},
		update_modified=False)
	return code


def check_otp(doc, code):
	if not doc.otp_hash:
		frappe.throw(frappe._("No code was issued for this request"))
	if doc.otp_expires and get_datetime(doc.otp_expires) < now_datetime():
		frappe.throw(frappe._("The code has expired; send a new one"))
	if _hash(str(code or "").strip(), doc.name) != doc.otp_hash:
		frappe.throw(frappe._("The code is not correct"))


def user_contacts(user):
	u = frappe.db.get_value("User", user, ["email", "mobile_no", "phone"], as_dict=True) or {}
	return u.get("mobile_no") or u.get("phone"), u.get("email")
