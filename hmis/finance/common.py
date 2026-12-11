"""Shared helpers: settings, roles, customers, accounts, cashier shift stamping and Payment Entries."""

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, nowdate

from hmis.engine import finance as F

CASH_ROLES = ("HMIS Billing", "HMIS Front Desk", "Accounts User", "Accounts Manager", "HMIS Administrator", "System Manager")
MONEY_OUT_ROLES = ("HMIS Billing", "Accounts Manager", "HMIS Administrator", "System Manager")

METHOD_MODES = {"Cash": None, "Cheque": "Cheque", "Bank Transfer": "Wire Transfer", "Card Reversal": "Credit Card", "M-Pesa": None, "Other": None}


def settings():
	return frappe.get_cached_doc("HMIS Finance Settings")


def secret(field):
	from frappe.utils.password import get_decrypted_password

	return get_decrypted_password("HMIS Finance Settings", "HMIS Finance Settings", field, raise_exception=False) or ""


def site_secret():
	from frappe.utils.password import get_encryption_key

	return get_encryption_key()


def need(roles, what):
	if frappe.session.user != "Administrator" and not set(frappe.get_roles()) & set(roles):
		frappe.throw(_("You are not allowed to {0}").format(what), frappe.PermissionError)


def guard(fn, *a, **kw):
	try:
		return fn(*a, **kw)
	except F.FinanceRuleError as e:
		frappe.throw(str(e), title=_("Finance rule"))


def as_system(fn, *a, **kw):
	"""Run an accounting step as Administrator once the caller's role has been checked; frappe.flags.hmis_actor keeps the real user."""
	user = frappe.session.user
	prev = frappe.flags.get("hmis_actor")
	frappe.flags.hmis_actor = prev or user
	try:
		if user == "Administrator":
			return fn(*a, **kw)
		frappe.set_user("Administrator")
		try:
			return fn(*a, **kw)
		finally:
			frappe.set_user(user)
	finally:
		frappe.flags.hmis_actor = prev


def actor():
	return frappe.flags.get("hmis_actor") or frappe.session.user


# --------------------------------------------------------------------------- customers and accounts


def customer_for(patient):
	customer = frappe.db.get_value("Patient", patient, "customer")
	if not customer:
		from hmis.healthcare.doctype.patient.patient import create_customer

		create_customer(frappe.get_doc("Patient", patient))
		customer = frappe.db.get_value("Patient", patient, "customer")
	if not customer:
		frappe.throw(_("Patient {0} has no customer; check Selling Settings (customer group and territory)").format(patient))
	return customer


def mode_for(method, explicit=None):
	if explicit:
		return explicit
	s = settings()
	if method == "Cash":
		return s.cash_mode_of_payment or "Cash"
	if method == "M-Pesa":
		return s.mpesa_mode_of_payment or "M-Pesa"
	mop = METHOD_MODES.get(method)
	if mop and frappe.db.exists("Mode of Payment", mop):
		return mop
	frappe.throw(_("Choose the mode of payment for a {0}").format(method))


def mode_account(mode_of_payment, company):
	acc = frappe.db.get_value("Mode of Payment Account", {"parent": mode_of_payment, "company": company}, "default_account")
	if acc:
		return acc
	kind = frappe.db.get_value("Mode of Payment", mode_of_payment, "type")
	field = "default_bank_account" if kind == "Bank" else "default_cash_account"
	acc = frappe.db.get_value("Company", company, field) or frappe.db.get_value("Company", company, "default_cash_account")
	if not acc:
		frappe.throw(_("Set an account for {0} in company {1}").format(mode_of_payment, company))
	return acc


# --------------------------------------------------------------------------- cashier shifts


def open_shift(user, company):
	return frappe.db.get_value("HMIS Cashier Shift", {"user": user, "company": company, "status": "Open"}, "name")


def shift_for(company, required=None):
	user = actor()
	shift = open_shift(user, company)
	if not shift and (cint(settings().require_open_shift) if required is None else required) and user != "Administrator":
		frappe.throw(_("Open a cashier shift before taking or paying out money"), title=_("No open shift"))
	return shift


def stamp(pe, company):
	"""Cashier, shift and HMIS links on a Payment Entry."""
	if pe.meta.has_field("hmis_cashier"):
		pe.hmis_cashier = actor()
		pe.hmis_cashier_shift = shift_for(company)


def payment_entry_validate(doc, method=None):
	"""Payment Entry validate: a cashier's own entries made outside HMIS screens still land in the open shift."""
	if doc.meta.has_field("hmis_cashier_shift") and not doc.hmis_cashier_shift and doc.party_type == "Customer":
		shift = open_shift(frappe.session.user, doc.company)
		if shift:
			doc.hmis_cashier_shift = shift
			doc.hmis_cashier = frappe.session.user


# --------------------------------------------------------------------------- payment entries


def _pe(*a, **kw):
	return as_system(_pe_inner, *a, **kw)


def _pe_inner(payment_type, company, customer, amount, mode_of_payment, reference_no=None, reference_date=None, remarks=None, links=None):
	from erpnext.accounts.party import get_party_account

	amount = flt(amount)
	if amount <= 0:
		frappe.throw(_("Amount must be more than zero"))
	currency = frappe.db.get_value("Company", company, "default_currency")
	party_acc = get_party_account("Customer", customer, company)
	cash_acc = mode_account(mode_of_payment, company)
	pe = frappe.new_doc("Payment Entry")
	pe.update({"payment_type": payment_type, "company": company, "posting_date": nowdate(), "mode_of_payment": mode_of_payment,
		"party_type": "Customer", "party": customer, "paid_amount": amount, "received_amount": amount, "source_exchange_rate": 1, "target_exchange_rate": 1,
		"paid_from": party_acc if payment_type == "Receive" else cash_acc, "paid_to": cash_acc if payment_type == "Receive" else party_acc,
		"paid_from_account_currency": currency, "paid_to_account_currency": currency,
		"reference_no": reference_no or frappe.generate_hash(length=10).upper(), "reference_date": reference_date or nowdate(), "remarks": remarks})
	for k, v in (links or {}).items():
		if v and pe.meta.has_field(k):
			pe.set(k, v)
	stamp(pe, company)
	pe.insert(ignore_permissions=True)
	pe.submit()
	return pe.name


def receive(company, customer, amount, mode_of_payment, **kw):
	"""Money in, not yet allocated: a deposit or advance that later invoices draw on."""
	return _pe("Receive", company, customer, amount, mode_of_payment, **kw)


def pay_out(company, customer, amount, mode_of_payment, **kw):
	"""Money out to the patient (refund of an advance or credit). ERPNext v14 refuses a Payment Entry paying a customer
	without a credit note, so there the refund is a Journal Entry instead (returned as 'Journal Entry:<name>')."""
	try:
		return _pe("Pay", company, customer, amount, mode_of_payment, **kw)
	except Exception as e:
		if type(e).__name__ != "InvalidPaymentEntry":
			raise
		frappe.clear_messages()
		return "Journal Entry:" + as_system(_je_refund, company, customer, amount, mode_of_payment, **kw)


def _je_refund(company, customer, amount, mode_of_payment, reference_no=None, reference_date=None, remarks=None, links=None):
	from erpnext.accounts.party import get_party_account

	je = frappe.new_doc("Journal Entry")
	je.update({"voucher_type": "Bank Entry" if frappe.db.get_value("Mode of Payment", mode_of_payment, "type") == "Bank" else "Cash Entry",
		"company": company, "posting_date": nowdate(), "cheque_no": reference_no or frappe.generate_hash(length=10).upper(),
		"cheque_date": reference_date or nowdate(), "user_remark": remarks, "mode_of_payment": mode_of_payment})
	je.append("accounts", {"account": get_party_account("Customer", customer, company), "party_type": "Customer", "party": customer,
		"debit_in_account_currency": flt(amount), "is_advance": "Yes"})
	je.append("accounts", {"account": mode_account(mode_of_payment, company), "credit_in_account_currency": flt(amount)})
	for k, v in (links or {}).items():
		if v and je.meta.has_field(k):
			je.set(k, v)
	je.insert(ignore_permissions=True)
	je.submit()
	return je.name


def pay_invoice(*a, **kw):
	"""Submit the invoice if draft and receive the outstanding (or given) amount against it."""
	return as_system(_pay_invoice, *a, **kw)


def _pay_invoice(invoice, mode_of_payment, amount=None, reference_no=None, links=None):
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	si = frappe.get_doc("Sales Invoice", invoice)
	if si.docstatus == 0:
		si.submit()
	if flt(si.outstanding_amount) <= 0:
		return None
	pe = get_payment_entry("Sales Invoice", invoice, party_amount=flt(amount) or None)
	pe.mode_of_payment = mode_of_payment
	pe.paid_to = mode_account(mode_of_payment, si.company)
	pe.reference_no = reference_no or invoice
	pe.reference_date = nowdate()
	links = dict(links or {}, hmis_patient=si.get("hmis_patient"), hmis_admission=si.get("hmis_admission"))
	for k, v in links.items():
		if v and pe.meta.has_field(k):
			pe.set(k, v)
	stamp(pe, si.company)
	pe.insert(ignore_permissions=True)
	pe.submit()
	return pe.name


def pay_credit_note(*a, **kw):
	"""Pay money out against a credit note's negative outstanding."""
	return as_system(_pay_credit_note, *a, **kw)


def _pay_credit_note(credit_note, mode_of_payment, amount, reference_no=None, links=None):
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	si = frappe.get_doc("Sales Invoice", credit_note)
	pe = get_payment_entry("Sales Invoice", credit_note)
	ref = pe.references[0]
	if flt(amount) < abs(flt(ref.outstanding_amount)) - 0.005:  # part of the credit
		ref.allocated_amount = flt(amount) * (1 if flt(ref.outstanding_amount) > 0 else -1)
		pe.paid_amount = pe.received_amount = flt(amount)
	pe.mode_of_payment = mode_of_payment
	pe.paid_from = mode_account(mode_of_payment, si.company)
	pe.reference_no = reference_no or credit_note
	pe.reference_date = nowdate()
	for k, v in (links or {}).items():
		if v and pe.meta.has_field(k):
			pe.set(k, v)
	stamp(pe, si.company)
	pe.insert(ignore_permissions=True)
	pe.submit()
	return pe.name


def customer_credit(customer, company):
	"""Unused money the hospital holds for this customer (positive) — advances and credit notes not yet used."""
	from erpnext.accounts.utils import get_balance_on

	bal = flt(as_system(get_balance_on, party_type="Customer", party=customer, company=company))
	return round(max(0, -bal), 2)


def admission_credit(admission):
	"""Advance left for one admission after its final invoice drew on it: unallocated receipts less refunds paid."""
	r = frappe.db.sql("""select coalesce(sum(case when payment_type='Receive' then unallocated_amount else -unallocated_amount end), 0)
		from `tabPayment Entry` where docstatus=1 and party_type='Customer' and hmis_admission=%s""", admission)
	je = 0
	if frappe.get_meta("Journal Entry").has_field("hmis_admission"):  # v14 refunds
		je = frappe.db.sql("""select coalesce(sum(a.debit_in_account_currency), 0) from `tabJournal Entry Account` a join `tabJournal Entry` j on j.name=a.parent
			where j.docstatus=1 and j.hmis_admission=%s and a.party_type='Customer'""", admission)[0][0]
	return round(max(0, (flt(r[0][0]) if r else 0) - flt(je)), 2)


def cancel_pe(name):
	as_system(_cancel_pe, name)


def _cancel_pe(name):
	if name and name.startswith("Journal Entry:"):
		je = frappe.get_doc("Journal Entry", name.split(":", 1)[1])
		if je.docstatus == 1:
			je.flags.ignore_permissions = True
			je.cancel()
		return
	if name and frappe.db.get_value("Payment Entry", name, "docstatus") == 1:
		pe = frappe.get_doc("Payment Entry", name)
		pe.flags.ignore_permissions = True
		pe.cancel()


def now():
	return now_datetime()
