from datetime import date, datetime, time
from decimal import Decimal

from hmis.engine import workforce as W

D = date(2026, 12, 7)  # Monday


def test_day_shift_and_overnight_shift():
	day = W.Shift(D, None, time(8), time(16))
	assert day.covers(datetime(2026, 12, 7, 9))
	assert not day.covers(datetime(2026, 12, 7, 16))  # end exclusive
	night = W.Shift(D, D, time(20), time(8))
	assert night.covers(datetime(2026, 12, 7, 23))
	assert night.covers(datetime(2026, 12, 8, 7, 59))  # tail of Monday's night shift
	assert not night.covers(datetime(2026, 12, 8, 21))  # assignment ended Monday
	assert not night.covers(datetime(2026, 12, 6, 23))  # before assignment


def test_availability_leave_holiday_shift():
	m = datetime(2026, 12, 9, 10)
	lv = W.Leave(date(2026, 12, 8), date(2026, 12, 10), leave_type="Annual")
	a = W.availability(m, leaves=[lv])
	assert not a.available and a.code == "LEAVE"
	assert W.availability(m, holidays=[m.date()]).code == "HOLIDAY"
	# working a shift on a public holiday is allowed
	assert W.availability(m, shifts=[W.Shift(m.date(), m.date(), time(8), time(17))], holidays=[m.date()]).available
	assert W.availability(m, require_shift=True).code == "OFF_SHIFT"
	assert W.availability(m).available


def test_half_day_leave():
	hd = W.Leave(D, D, half_day_date=D, leave_type="Casual")
	assert not W.availability(datetime(2026, 12, 7, 10), leaves=[hd]).available
	assert W.availability(datetime(2026, 12, 7, 14), leaves=[hd]).available


def test_affected_dates():
	assert W.affected_dates(W.Leave(D, date(2026, 12, 9))) == [D, date(2026, 12, 8), date(2026, 12, 9)]


LIC = W.CredentialType("Medical Licence", {"Doctor"}, {"Prescribing", "Record Access"}, warn_days=30, grace_days=7)
BLS = W.CredentialType("BLS", set(), {"Appointments"}, warn_days=14, mandatory=False)


def test_credentials_states():
	today = date(2026, 12, 5)
	st = lambda creds, staff="Doctor": {s.credential_type: s for s in W.credential_status([LIC, BLS], creds, staff, today)}
	assert st([])["Medical Licence"].status == W.MISSING
	assert "BLS" not in st([])  # optional and absent -> nothing
	assert st([W.Credential("Medical Licence", date(2027, 6, 1))])["Medical Licence"].status == W.VALID
	assert st([W.Credential("Medical Licence", date(2026, 12, 20))])["Medical Licence"].status == W.EXPIRING
	g = st([W.Credential("Medical Licence", date(2026, 12, 1))])["Medical Licence"]
	assert g.status == W.GRACE and not g.blocks
	e = st([W.Credential("Medical Licence", date(2026, 11, 1))])["Medical Licence"]
	assert e.status == W.EXPIRED and e.blocks == {"Prescribing", "Record Access"}
	assert W.blocked_actions([e]) == {"Prescribing", "Record Access"}
	# newest credential wins; unverified ignored
	both = [W.Credential("Medical Licence", date(2026, 11, 1)), W.Credential("Medical Licence", date(2027, 11, 1))]
	assert st(both)["Medical Licence"].status == W.VALID
	assert st([W.Credential("Medical Licence", date(2027, 1, 1), verified=False)])["Medical Licence"].status == W.MISSING
	# nurse is not required to hold a medical licence
	assert "Medical Licence" not in st([], staff="Nurse")
	assert st([W.Credential("BLS", None)])["BLS"].status == W.VALID


RULES = [
	W.FeeRule("all-30", share_pct=30),
	W.FeeRule("lab-10", "Order Type", "Lab", share_pct=10),
	W.FeeRule("drA-surgery", "Item Group", "Surgery", practitioner="DR-A", share_pct=50),
	W.FeeRule("ecg-fixed", "Item", "ECG", fixed_amount=2000),
	W.FeeRule("collected", "Order Type", "Procedure", share_pct=40, basis=W.COLLECTED),
]


def test_fee_rule_precedence():
	assert W.match_fee_rule(RULES, W.FeeLine("CONS", 1, 10000, "DR-B", kind="Consultation")).name == "all-30"
	assert W.match_fee_rule(RULES, W.FeeLine("CBC", 1, 10000, "DR-B", kind="Lab")).name == "lab-10"
	assert W.match_fee_rule(RULES, W.FeeLine("APP", 1, 10000, "DR-A", item_group="Surgery")).name == "drA-surgery"
	assert W.match_fee_rule(RULES, W.FeeLine("APP", 1, 10000, "DR-B", item_group="Surgery")).name == "all-30"
	assert W.match_fee_rule(RULES, W.FeeLine("ECG", 1, 10000, "DR-B")).name == "ecg-fixed"


def test_fee_amounts_caps_and_reversal():
	shares = W.compute_fee_shares(RULES, [
		W.FeeLine("CONS", 1, 10000, "DR-B"),
		W.FeeLine("ECG", 2, 3000, "DR-B"),  # fixed 2000 x 2 = 4000 capped at line 3000
		W.FeeLine("CONS", -1, -10000, "DR-B"),  # credit note
		W.FeeLine("CONS", 1, 10000, ""),  # no practitioner -> no share
	])
	assert [s.share_amount for s in shares] == [Decimal("3000.00"), Decimal("3000.00"), Decimal("-3000.00")]
	assert W.compute_fee_shares([W.FeeRule("p", share_pct=33.333)], [W.FeeLine("X", 1, 100, "D")])[0].share_amount == Decimal("33.33")


def test_payable_basis():
	assert W.payable(W.BILLED, 500)
	assert not W.payable(W.COLLECTED, 500)
	assert W.payable(W.COLLECTED, 0)
