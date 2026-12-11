"""WhatsApp Cloud API: approval polls to approvers, payment requests and receipts to patients, and the webhook
that turns a tapped option (or a typed reply) into an approval decision.

Webhook: https://<site>/api/method/hmis.finance.whatsapp.webhook (GET = Meta's verification, POST = messages,
checked against the app secret). A reply is accepted only from the approver's own mobile number, and the
option id is signed so it cannot be reused for another request.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint

from hmis.engine import finance as F
from hmis.finance import common as C


def _log(recipient, message, status, ref=None, error=None, subject=None):
	frappe.get_doc({"doctype": "HMIS Communication Log", "channel": "WhatsApp", "recipient": recipient, "subject": (subject or "")[:140],
		"message": message, "status": status, "error": (error or "")[:500], "reference_doctype": ref[0] if ref else None,
		"reference_name": ref[1] if ref else None}).insert(ignore_permissions=True)


def _post(payload, ref=None, summary=""):
	s = C.settings()
	to = payload.get("to")
	if not cint(s.whatsapp_enabled):
		return None
	if cint(s.whatsapp_dry_run):
		mid = "dry." + frappe.generate_hash(length=12)
		_log(to, summary or json.dumps(payload)[:2000], "Dry Run", ref, subject=mid)
		return mid
	import requests

	url = f"https://graph.facebook.com/{s.wa_api_version or 'v21.0'}/{s.wa_phone_number_id}/messages"
	try:
		r = requests.post(url, json=payload, headers={"Authorization": f"Bearer {C.secret('wa_access_token')}"}, timeout=20)
		data = r.json() if r.content else {}
		if r.status_code >= 300:
			raise Exception((data.get("error") or {}).get("message") or r.text[:300])
		mid = ((data.get("messages") or [{}])[0]).get("id")
		_log(to, summary or json.dumps(payload)[:2000], "Sent", ref, subject=mid)
		return mid
	except Exception as e:
		_log(to, summary or json.dumps(payload)[:2000], "Failed", ref, error=str(e))
		return None


def send_text(phone, body, ref=None):
	return _post(F.whatsapp_text(C.guard(F.normalise_msisdn, phone), body), ref, body)


def send_poll(phone, body, options, ref=None, header=None):
	"""options = [(id, label)]; up to 3 as buttons, up to 10 as a list."""
	payload = C.guard(F.whatsapp_poll, C.guard(F.normalise_msisdn, phone), body, options, header=header)
	return _post(payload, ref, body + " | " + " / ".join(label for _i, label in options))


# --------------------------------------------------------------------------- webhook


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def webhook(**kw):
	from werkzeug.wrappers import Response

	s = C.settings()
	if frappe.request and frappe.request.method == "GET":
		args = frappe.request.args
		if args.get("hub.mode") == "subscribe" and s.wa_verify_token and args.get("hub.verify_token") == s.wa_verify_token:
			return Response(args.get("hub.challenge") or "", mimetype="text/plain")
		return Response("forbidden", status=403)
	raw = frappe.request.get_data() if frappe.request else b""
	if not F.verify_meta_signature(C.secret("wa_app_secret"), raw, frappe.get_request_header("X-Hub-Signature-256")):
		return Response("bad signature", status=401)
	try:
		body = json.loads(raw or b"{}")
	except ValueError:
		return Response("bad json", status=400)
	frappe.set_user("Administrator")
	for msg in F.parse_whatsapp_webhook(body):
		try:
			handle(msg)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			frappe.log_error(frappe.get_traceback(), "HMIS WhatsApp reply")
	return Response("ok", mimetype="text/plain")


def _user_by_phone(sender, candidates):
	for u in candidates:
		mobile = frappe.db.get_value("User", u, "mobile_no") or frappe.db.get_value("User", u, "phone")
		try:
			if mobile and F.normalise_msisdn(mobile) == F.normalise_msisdn(sender):
				return u
		except F.FinanceRuleError:
			continue
	return None


def handle(msg):
	"""One inbound message: an approval reply (signed option id, or '<request> <option>' typed)."""
	from hmis.finance import approvals

	parsed = None
	if msg.reply_id:
		parsed = F.parse_reply_id(C.site_secret(), msg.reply_id)
	elif msg.text:
		first = (msg.text.strip().split() or [""])[0]
		if frappe.db.exists("HMIS Approval Request", first):
			rule = frappe.db.get_value("HMIS Approval Request", first, "rule")
			_b, opts = approvals._band(rule)
			t = F.parse_text_reply(msg.text, opts)
			parsed = (t[0], t[1]) if t else None
	if not parsed:
		_log(msg.sender, (msg.text or msg.reply_title or "")[:500], "Sent", subject="inbound, not understood")
		return None
	request, index = parsed
	if not frappe.db.exists("HMIS Approval Request", request):
		return None
	req = frappe.get_doc("HMIS Approval Request", request)
	user = _user_by_phone(msg.sender, (req.approvers or "").split("\n"))
	if not user:
		send_text(msg.sender, _("This number is not an approver for {0}.").format(request))
		return None
	if req.status != "Pending":
		send_text(msg.sender, _("{0} is already {1}.").format(request, req.status))
		return req.status
	status = approvals.decide_option(request, index, user, "WhatsApp")
	_log(msg.sender, msg.reply_title or msg.text or "", "Sent", ("HMIS Approval Request", request), subject="inbound reply")
	send_text(msg.sender, _("{0}: {1}. Thank you.").format(request, status))
	return status
