import base64
import hashlib
import hmac
import json
from decimal import Decimal

import pytest

from hmis.engine import finance as F


def test_auto_and_timeout_rules():
	band = F.Band(0, 0, auto_approve_below=1000, timeout_minutes=30, on_timeout="Escalate")
	assert F.auto_decision(band, 999) == "Approve" and F.auto_decision(band, 1000) is None
	assert F.auto_decision(F.Band(), 1) is None
	assert F.timeout_action(band, 10, True) is None
	assert F.timeout_action(band, 31, True) == "Escalate"
	assert F.timeout_action(band, 31, False) is None
	assert F.timeout_action(F.Band(timeout_minutes=5, on_timeout="Reject"), 6, False) == "Reject"


def test_options_partial_and_reply_parsing():
	assert F.apply_option(F.Option("Half", "Approve Partial", 50), 3000) == ("Approved", Decimal("1500.00"))
	assert F.apply_option(F.Option("No", "Reject"), 3000)[0] == "Rejected"
	with pytest.raises(F.FinanceRuleError):
		F.apply_option(F.Option("Bad", "Approve Partial", 0), 10)
	opts = [F.Option("Approve"), F.Option("Reject", "Reject"), F.Option("Approve 50%", "Approve Partial", 50)]
	assert F.parse_text_reply("APR-0001 2", opts) == ("APR-0001", 1, None)
	assert F.parse_text_reply("APR-0001 approve 123456", opts) == ("APR-0001", 0, "123456")
	assert F.parse_text_reply("APR-0001 rej", opts) == ("APR-0001", 1, None)
	assert F.parse_text_reply("hello", opts) is None


def test_signed_reply_ids():
	rid = F.reply_id("s3cret", "APR-0001", 2)
	assert F.parse_reply_id("s3cret", rid) == ("APR-0001", 2)
	assert F.parse_reply_id("other", rid) is None
	assert F.parse_reply_id("s3cret", rid.replace("APR-0001", "APR-0002")) is None


def test_whatsapp_payloads_and_signature():
	p = F.whatsapp_poll("254712345678", "Approve refund?", [("a", "Approve"), ("b", "Reject")])
	assert p["interactive"]["type"] == "button" and len(p["interactive"]["action"]["buttons"]) == 2
	p = F.whatsapp_poll("254712345678", "Pick", [(str(i), f"Option {i}") for i in range(5)])
	assert p["interactive"]["type"] == "list" and len(p["interactive"]["action"]["sections"][0]["rows"]) == 5
	with pytest.raises(F.FinanceRuleError):
		F.whatsapp_poll("1", "x", [(str(i), "o") for i in range(11)])
	body = b'{"x":1}'
	sig = "sha256=" + hmac.new(b"appsecret", body, hashlib.sha256).hexdigest()
	assert F.verify_meta_signature("appsecret", body, sig) and not F.verify_meta_signature("appsecret", body + b" ", sig)
	hook = {"entry": [{"changes": [{"value": {"messages": [
		{"from": "254700000001", "id": "wamid.1", "type": "interactive", "interactive": {"type": "button_reply", "button_reply": {"id": "apr|X|0|abc", "title": "Approve"}}},
		{"from": "254700000001", "id": "wamid.2", "type": "text", "text": {"body": "APR-1 1"}}]}}]}]}
	msgs = F.parse_whatsapp_webhook(hook)
	assert (msgs[0].reply_id, msgs[1].text) == ("apr|X|0|abc", "APR-1 1")


def test_msisdn():
	assert F.normalise_msisdn("0712 345 678") == "254712345678"
	assert F.normalise_msisdn("+255 754 123 456") == "255754123456"
	assert F.normalise_msisdn("712345678") == "254712345678"
	with pytest.raises(F.FinanceRuleError):
		F.normalise_msisdn("12")


def test_stk_and_b2c():
	p = F.stk_payload("174379", "pk", "20261211093000", 1500.4, "254712345678", "https://x/cb", "ADM-2026-00012", "Deposit for admission")
	assert p["Amount"] == 1500 and p["AccountReference"] == "ADM-2026-000" and len(p["TransactionDesc"]) <= 13
	assert base64.b64decode(p["Password"]).decode() == "174379pk20261211093000"
	with pytest.raises(F.FinanceRuleError):
		F.stk_payload("1", "p", "t", 0.2, "2547", "u", "a", "d")
	ok = {"Body": {"stkCallback": {"MerchantRequestID": "m1", "CheckoutRequestID": "ws_CO_1", "ResultCode": 0, "ResultDesc": "ok",
		"CallbackMetadata": {"Item": [{"Name": "Amount", "Value": 1500}, {"Name": "MpesaReceiptNumber", "Value": "SLK4H7Q2LM"},
			{"Name": "PhoneNumber", "Value": 254712345678}]}}}}
	r = F.parse_stk_callback(ok)
	assert (r.ok, r.amount, r.receipt, r.phone) == (True, Decimal("1500.00"), "SLK4H7Q2LM", "254712345678")
	assert not F.parse_stk_callback({"Body": {"stkCallback": {"CheckoutRequestID": "ws_CO_2", "ResultCode": 1032, "ResultDesc": "Cancelled"}}}).ok
	res = F.parse_b2c_result({"Result": {"ResultCode": 0, "ResultDesc": "ok", "ConversationID": "c1", "OriginatorConversationID": "o1",
		"TransactionID": "TX1", "ResultParameters": {"ResultParameter": [{"Key": "TransactionAmount", "Value": 500}]}}})
	assert (res.ok, res.receipt, res.amount) == (True, "TX1", Decimal("500.00"))


def test_ip_invoices_split_and_merge():
	rows = [F.ChargeRow("c1", "BED", 1, "SHA", 2400, 600), F.ChargeRow("c2", "BED", 1, "SHA", 2400, 600),
		F.ChargeRow("c3", "DRUG", 10, None, 0, 500, discount=100), F.ChargeRow("c4", "XRAY", 1, "AAR", 2500, 0)]
	inv = F.ip_invoices(rows)
	assert set(inv) == {"SHA", "AAR", "PATIENT"}
	bed = next(x for x in inv["SHA"] if x.item_code == "BED")
	assert (bed.qty, bed.amount, bed.charges) == (2, Decimal("4800.00"), ["c1", "c2"])
	drug = next(x for x in inv["PATIENT"] if x.item_code == "DRUG")
	assert (drug.amount, drug.rate) == (Decimal("400.00"), Decimal("40.00"))
	with pytest.raises(F.FinanceRuleError):
		F.ip_invoices([F.ChargeRow("c9", "X", 1, None, 0, 100, discount=200)])


def test_allocate_advances():
	used, unused = F.allocate_advances([("PE1", 20000), ("PE2", 10000)], 25000)
	assert used == [("PE1", Decimal("20000.00")), ("PE2", Decimal("5000.00"))] and unused == Decimal("5000.00")
	used, unused = F.allocate_advances([("PE1", 1000)], 5000)
	assert used == [("PE1", Decimal("1000.00"))] and unused == 0


def test_payout_methods():
	F.check_payout("Cash")
	with pytest.raises(F.FinanceRuleError, match="cheque"):
		F.check_payout("Cheque", cheque_no="000123")
	F.check_payout("Cheque", cheque_no="000123", cheque_date="2026-12-11")
	with pytest.raises(F.FinanceRuleError):
		F.check_payout("M-Pesa")
	with pytest.raises(F.FinanceRuleError):
		F.check_payout("Bitcoin")


def test_partial_returns_items_and_services():
	lines = [F.ReturnLine("r1", "AMOX", 20, 25, already_returned_qty=5, qty=10, is_stock=True),
		F.ReturnLine("r2", "PHYSIO", 5, 2000, qty=2), F.ReturnLine("r3", "PROC", 1, 10000, amount=4000)]
	assert F.check_return(lines) == Decimal("250.00") + Decimal("4000.00") + Decimal("4000.00")
	with pytest.raises(F.FinanceRuleError, match="only 15"):
		F.check_return([F.ReturnLine("r1", "AMOX", 20, 25, already_returned_qty=5, qty=16, is_stock=True)])
	with pytest.raises(F.FinanceRuleError, match="by quantity"):
		F.check_return([F.ReturnLine("r1", "AMOX", 20, 25, amount=10, is_stock=True)])
	with pytest.raises(F.FinanceRuleError, match="left to return"):
		F.check_return([F.ReturnLine("r3", "PROC", 1, 10000, already_returned_amount=7000, amount=4000)])
	with pytest.raises(F.FinanceRuleError):
		F.check_return([F.ReturnLine("r3", "PROC", 1, 10000)])


def test_shift_summary():
	s = F.shift_summary(5000, [F.Movement("Cash", 12000), F.Movement("M-Pesa", 8000), F.Movement("Cash", -3000)], counted_cash=13900)
	assert s["expected_cash"] == Decimal("14000.00") and s["difference"] == Decimal("-100.00")
	assert s["by_mode"]["M-Pesa"] == Decimal("8000.00") and s["total"] == Decimal("17000.00")
	assert json.loads(F.as_json({"a": Decimal("1.50")})) == {"a": "1.50"}
