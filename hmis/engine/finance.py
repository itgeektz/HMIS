"""Money rules free of Frappe: approvals (auto rules, timeouts, WhatsApp poll replies), M-Pesa and
WhatsApp payloads, the inpatient final bill, returns, refund methods and cashier shift totals."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


class FinanceRuleError(Exception):
	"""A money rule refused the action; the message is for the user."""


def money(x) -> Decimal:
	return Decimal(str(x or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# =========================================================================== approvals

APPROVE, REJECT, PARTIAL, INFO = "Approve", "Reject", "Approve Partial", "Need Info"


@dataclass
class Option:
	label: str
	action: str = APPROVE  # Approve | Reject | Approve Partial | Need Info
	percent: float = 0  # for Approve Partial


DEFAULT_OPTIONS = [Option("Approve", APPROVE), Option("Reject", REJECT)]


@dataclass
class Band:
	"""One approver rule band, as the engine needs it."""

	min_amount: float = 0
	max_amount: float = 0  # 0 = no upper bound
	auto_approve_below: float = 0  # amounts strictly below are approved without a person (0 = never)
	timeout_minutes: int = 0  # 0 = wait for ever
	on_timeout: str = "Wait"  # Wait | Escalate | Approve | Reject
	options: List[Option] = field(default_factory=list)


def auto_decision(band: Optional[Band], amount) -> Optional[str]:
	if band and band.auto_approve_below and money(amount) < money(band.auto_approve_below):
		return APPROVE
	return None


def timeout_action(band: Optional[Band], age_minutes: float, has_escalation: bool) -> Optional[str]:
	"""What to do with a pending request of this age: None (keep waiting), Escalate, Approve or Reject."""
	if not band or not band.timeout_minutes or age_minutes < band.timeout_minutes:
		return None
	if band.on_timeout == "Escalate":
		return "Escalate" if has_escalation else None
	if band.on_timeout in (APPROVE, REJECT):
		return band.on_timeout
	return None


def apply_option(option: Option, amount) -> Tuple[str, Decimal]:
	"""(status, approved amount) for a chosen option."""
	if option.action == APPROVE:
		return "Approved", money(amount)
	if option.action == REJECT:
		return "Rejected", money(0)
	if option.action == PARTIAL:
		if not 0 < option.percent < 100:
			raise FinanceRuleError(f"Option {option.label}: a partial approval needs a percent between 0 and 100")
		return "Approved", money(Decimal(str(amount)) * Decimal(str(option.percent)) / 100)
	if option.action == INFO:
		return "Pending", money(0)
	raise FinanceRuleError(f"Unknown approval action {option.action}")


def sign(secret: str, *parts) -> str:
	msg = "|".join(str(p) for p in parts).encode()
	return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()[:16]


def reply_id(secret: str, request: str, index: int) -> str:
	"""Id carried by a WhatsApp button / list row; signed so it cannot be forged for another request."""
	return f"apr|{request}|{index}|{sign(secret, request, index)}"


def parse_reply_id(secret: str, rid: str) -> Optional[Tuple[str, int]]:
	m = re.fullmatch(r"apr\|([^|]+)\|(\d+)\|([0-9a-f]{16})", rid or "")
	if not m:
		return None
	request, index, sig = m.group(1), int(m.group(2)), m.group(3)
	if not hmac.compare_digest(sig, sign(secret, request, index)):
		return None
	return request, index


def parse_text_reply(text: str, options: Sequence[Option]) -> Optional[Tuple[str, int, Optional[str]]]:
	"""A typed reply: '<request> <option number or label> [code]', e.g. 'APR-0012 1 482913' or 'APR-0012 approve'.

	Returns (request, option index, code) or None."""
	parts = (text or "").strip().split()
	if len(parts) < 2:
		return None
	request, choice = parts[0], parts[1]
	code = parts[2] if len(parts) > 2 else None
	opts = list(options) or DEFAULT_OPTIONS
	if choice.isdigit() and 1 <= int(choice) <= len(opts):
		return request, int(choice) - 1, code
	low = choice.lower()
	for i, o in enumerate(opts):
		if o.label.lower() == low or o.label.lower().startswith(low) and len(low) >= 3:
			return request, i, code
	return None


# =========================================================================== WhatsApp Cloud API


def normalise_msisdn(phone: str, country_code: str = "254") -> str:
	"""'0712 345 678' / '+254712345678' / '712345678' -> '254712345678'."""
	digits = re.sub(r"\D", "", phone or "")
	if not digits:
		raise FinanceRuleError("A phone number is needed")
	if digits.startswith("0"):
		digits = country_code + digits[1:]
	elif len(digits) == 9:
		digits = country_code + digits
	if not 11 <= len(digits) <= 13:
		raise FinanceRuleError(f"{phone} is not a valid mobile number")
	return digits


def whatsapp_poll(to: str, body: str, options: Sequence[Tuple[str, str]], header: Optional[str] = None, footer: Optional[str] = None) -> dict:
	"""Interactive message: up to 3 options as reply buttons, 4-10 as a list ('poll'). options = [(id, label)]."""
	if not options:
		raise FinanceRuleError("A poll needs at least one option")
	if len(options) > 10:
		raise FinanceRuleError("WhatsApp allows at most 10 options")
	interactive: dict = {"body": {"text": body[:1024]}}
	if header:
		interactive["header"] = {"type": "text", "text": header[:60]}
	if footer:
		interactive["footer"] = {"text": footer[:60]}
	if len(options) <= 3:
		interactive["type"] = "button"
		interactive["action"] = {"buttons": [{"type": "reply", "reply": {"id": i[:256], "title": t[:20]}} for i, t in options]}
	else:
		interactive["type"] = "list"
		interactive["action"] = {"button": "Choose", "sections": [{"title": "Options", "rows": [{"id": i[:200], "title": t[:24]} for i, t in options]}]}
	return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "interactive", "interactive": interactive}


def whatsapp_text(to: str, body: str) -> dict:
	return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "text", "text": {"preview_url": False, "body": body[:4096]}}


def verify_meta_signature(app_secret: str, raw_body: bytes, header: Optional[str]) -> bool:
	if not app_secret or not header or not header.startswith("sha256="):
		return False
	expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
	return hmac.compare_digest(expected, header.split("=", 1)[1])


@dataclass
class InboundMessage:
	sender: str
	message_id: str
	reply_id: Optional[str] = None  # button / list reply id
	reply_title: Optional[str] = None
	text: Optional[str] = None
	context_id: Optional[str] = None  # the message being replied to


def parse_whatsapp_webhook(body: dict) -> List[InboundMessage]:
	out = []
	for entry in body.get("entry") or []:
		for change in entry.get("changes") or []:
			for m in (change.get("value") or {}).get("messages") or []:
				msg = InboundMessage(sender=m.get("from", ""), message_id=m.get("id", ""), context_id=(m.get("context") or {}).get("id"))
				if m.get("type") == "interactive":
					it = m.get("interactive") or {}
					rep = it.get("button_reply") or it.get("list_reply") or {}
					msg.reply_id, msg.reply_title = rep.get("id"), rep.get("title")
				elif m.get("type") == "button":  # template quick-reply button
					msg.reply_id, msg.reply_title = (m.get("button") or {}).get("payload"), (m.get("button") or {}).get("text")
				elif m.get("type") == "text":
					msg.text = (m.get("text") or {}).get("body")
				out.append(msg)
	return out


# =========================================================================== M-Pesa (Daraja)


def stk_password(shortcode: str, passkey: str, timestamp: str) -> str:
	return base64.b64encode(f"{shortcode}{passkey}{timestamp}".encode()).decode()


def stk_payload(shortcode: str, passkey: str, timestamp: str, amount, phone: str, callback_url: str, account_ref: str, description: str,
	transaction_type: str = "CustomerPayBillOnline", party_b: Optional[str] = None) -> dict:
	amt = int(money(amount).to_integral_value(rounding=ROUND_HALF_UP))
	if amt < 1:
		raise FinanceRuleError("M-Pesa amounts are whole shillings of at least 1")
	return {"BusinessShortCode": shortcode, "Password": stk_password(shortcode, passkey, timestamp), "Timestamp": timestamp,
		"TransactionType": transaction_type, "Amount": amt, "PartyA": phone, "PartyB": party_b or shortcode, "PhoneNumber": phone,
		"CallBackURL": callback_url, "AccountReference": account_ref[:12], "TransactionDesc": description[:13]}


@dataclass
class StkResult:
	checkout_request_id: str
	merchant_request_id: str
	ok: bool
	result_code: int
	result_desc: str
	amount: Decimal = Decimal("0")
	receipt: Optional[str] = None
	phone: Optional[str] = None


def parse_stk_callback(body: dict) -> StkResult:
	cb = ((body or {}).get("Body") or {}).get("stkCallback") or {}
	if not cb.get("CheckoutRequestID"):
		raise FinanceRuleError("Not an STK callback")
	items = {i.get("Name"): i.get("Value") for i in ((cb.get("CallbackMetadata") or {}).get("Item") or [])}
	code = int(cb.get("ResultCode", -1))
	return StkResult(cb["CheckoutRequestID"], cb.get("MerchantRequestID", ""), code == 0, code, cb.get("ResultDesc", ""),
		money(items.get("Amount")), items.get("MpesaReceiptNumber"), str(items.get("PhoneNumber") or "") or None)


def b2c_payload(initiator: str, security_credential: str, command: str, amount, shortcode: str, phone: str, remarks: str, result_url: str,
	timeout_url: str, occasion: str = "") -> dict:
	amt = int(money(amount).to_integral_value(rounding=ROUND_HALF_UP))
	if amt < 10:
		raise FinanceRuleError("M-Pesa B2C payouts are at least 10")
	return {"InitiatorName": initiator, "SecurityCredential": security_credential, "CommandID": command, "Amount": amt, "PartyA": shortcode,
		"PartyB": phone, "Remarks": remarks[:100], "QueueTimeOutURL": timeout_url, "ResultURL": result_url, "Occasion": occasion[:100]}


@dataclass
class B2CResult:
	conversation_id: str
	originator_conversation_id: str
	ok: bool
	result_code: int
	result_desc: str
	receipt: Optional[str] = None
	amount: Decimal = Decimal("0")


def parse_b2c_result(body: dict) -> B2CResult:
	r = (body or {}).get("Result") or {}
	if not r.get("ConversationID") and not r.get("OriginatorConversationID"):
		raise FinanceRuleError("Not a B2C result")
	params = {p.get("Key"): p.get("Value") for p in ((r.get("ResultParameters") or {}).get("ResultParameter") or [])}
	code = int(r.get("ResultCode", -1))
	return B2CResult(r.get("ConversationID", ""), r.get("OriginatorConversationID", ""), code == 0, code, r.get("ResultDesc", ""),
		params.get("TransactionReceipt") or r.get("TransactionID"), money(params.get("TransactionAmount")))


# =========================================================================== inpatient final bill


@dataclass
class ChargeRow:
	name: str
	item_code: str
	qty: float
	payer_key: Optional[str]
	payer_share: float
	cash_share: float
	discount: float = 0


@dataclass
class InvoiceLine:
	item_code: str
	qty: float
	rate: Decimal
	amount: Decimal
	charges: List[str]


def ip_invoices(rows: Iterable[ChargeRow]) -> Dict[str, List[InvoiceLine]]:
	"""Group active IP charges into invoice lines: one invoice per payer key and one 'PATIENT' invoice.

	Lines with the same item and unit price are merged; the patient's lines are net of discounts."""
	out: Dict[str, Dict[Tuple[str, Decimal], InvoiceLine]] = {}

	def add(key, item, qty, amount, charge):
		amount = money(amount)
		if amount <= 0 or qty <= 0:
			return
		rate = money(amount / Decimal(str(qty)))
		bucket = out.setdefault(key, {})
		k = (item, rate)
		if k in bucket:
			ln = bucket[k]
			ln.qty += qty
			ln.amount = money(ln.amount + amount)
			ln.charges.append(charge)
		else:
			bucket[k] = InvoiceLine(item, qty, rate, amount, [charge])

	for r in rows:
		if r.payer_share and r.payer_key:
			add(r.payer_key, r.item_code, r.qty, r.payer_share, r.name)
		net = money(r.cash_share) - money(r.discount)
		if net < 0:
			raise FinanceRuleError(f"Charge {r.name}: the discount is larger than the patient's share")
		add("PATIENT", r.item_code, r.qty, net, r.name)
	return {k: list(v.values()) for k, v in out.items()}


def allocate_advances(advances: Sequence[Tuple[str, float]], due) -> Tuple[List[Tuple[str, Decimal]], Decimal]:
	"""Use advances in order against the amount due: ([(advance, allocated)], unused total)."""
	left = money(due)
	used = []
	unused = Decimal("0")
	for name, amt in advances:
		a = money(amt)
		take = min(a, left)
		if take > 0:
			used.append((name, take))
			left -= take
		unused += a - take
	return used, money(unused)


# =========================================================================== returns and refunds

PAYOUT_METHODS = ("Cash", "Cheque", "Bank Transfer", "M-Pesa", "Card Reversal", "Other")


def check_payout(method: str, *, cheque_no=None, cheque_date=None, bank_reference=None, phone=None) -> None:
	if method not in PAYOUT_METHODS:
		raise FinanceRuleError(f"Unknown payout method {method}")
	if method == "Cheque" and not (cheque_no and cheque_date):
		raise FinanceRuleError("A cheque refund needs the cheque number and date")
	if method in ("Bank Transfer", "Card Reversal") and not bank_reference:
		raise FinanceRuleError(f"A {method.lower()} needs its reference")
	if method == "M-Pesa" and not phone:
		raise FinanceRuleError("An M-Pesa refund needs the phone number")


@dataclass
class ReturnLine:
	key: str  # invoice row
	item_code: str
	invoiced_qty: float
	rate: float
	already_returned_qty: float = 0
	already_returned_amount: float = 0
	qty: float = 0  # quantity returned now
	amount: float = 0  # optional partial value of a service (qty stays as invoiced share)
	is_stock: bool = False


def check_return(lines: Sequence[ReturnLine]) -> Decimal:
	"""Validate a (partial) return and give its value.

	Items: whole quantities up to what is left. Services: a quantity, or a partial amount of a line up to what is left."""
	total = Decimal("0")
	picked = [ln for ln in lines if ln.qty or ln.amount]
	if not picked:
		raise FinanceRuleError("Choose at least one line to return")
	for ln in picked:
		left_qty = ln.invoiced_qty - ln.already_returned_qty
		left_amount = money(ln.invoiced_qty * ln.rate) - money(ln.already_returned_amount)
		if ln.qty < 0 or ln.amount < 0:
			raise FinanceRuleError(f"{ln.item_code}: negative return")
		if ln.is_stock:
			if ln.amount:
				raise FinanceRuleError(f"{ln.item_code}: items are returned by quantity, not by amount")
			if ln.qty > left_qty + 1e-9:
				raise FinanceRuleError(f"{ln.item_code}: only {left_qty:g} left to return")
			total += money(Decimal(str(ln.qty)) * Decimal(str(ln.rate)))
		else:
			value = money(ln.amount) if ln.amount else money(Decimal(str(ln.qty)) * Decimal(str(ln.rate)))
			if ln.qty > left_qty + 1e-9:
				raise FinanceRuleError(f"{ln.item_code}: only {left_qty:g} left to return")
			if value > left_amount:
				raise FinanceRuleError(f"{ln.item_code}: only {left_amount} left to return")
			total += value
	return money(total)


# =========================================================================== cashier shift


@dataclass
class Movement:
	mode: str
	amount: float  # money in positive, money out negative


def shift_summary(opening_float, movements: Iterable[Movement], counted_cash=None, cash_mode: str = "Cash") -> dict:
	by_mode: Dict[str, Decimal] = {}
	for m in movements:
		by_mode[m.mode] = money(by_mode.get(m.mode, Decimal("0")) + money(m.amount))
	expected_cash = money(opening_float) + by_mode.get(cash_mode, Decimal("0"))
	out = {"by_mode": by_mode, "expected_cash": expected_cash, "total": money(sum(by_mode.values(), Decimal("0")))}
	if counted_cash is not None:
		out["counted_cash"] = money(counted_cash)
		out["difference"] = money(counted_cash) - expected_cash
	return out


def as_json(x) -> str:
	return json.dumps(x, default=str)
