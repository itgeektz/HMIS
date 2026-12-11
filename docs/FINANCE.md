# Money: payments, deposits, final bills, refunds, returns, approvals

Module **HMIS Finance** (`hmis/finance/`, rules in `hmis/engine/finance.py`). Everything posts to ERPNext accounting: Payment Entries and Sales Invoices, so the ledgers, receivables and bank reconciliation stay standard. Settings: **HMIS Finance Settings**; approver bands: **HMIS Approver Rule**. Every channel is a switch.

## Money in

| What | How it is booked |
|---|---|
| OPD consultation fee, visit bill, pharmacy bill | Sales Invoice; *Collect payment* (any mode, with reference) = Payment Entry against it |
| Inpatient deposit (desk or M-Pesa) | HMIS Deposit → Payment Entry *Receive*, unallocated (an advance on the patient's account, tagged with the admission) |
| M-Pesa STK push | HMIS Payment Request → STK push to the patient's phone → on M-Pesa's confirmation the money is posted where it belongs (deposit, consultation fee, invoice, or an advance). Callbacks are idempotent; a cancelled prompt marks the request Cancelled |

Modes of payment are ERPNext's (Cash, M-Pesa, Card, Cheque, Wire Transfer ...), each with its account per company. Receipts can go to the patient by WhatsApp.

## Inpatient final bill

At **bill lock** HMIS makes one Sales Invoice per payer (insurer, SHA, corporate) and one for the patient's share, from the active IP charges (merged by item and price, approved discounts already netted). The admission's deposits are applied to the patient's invoice as advances. The gate pass checks the patient invoice's outstanding and any money owed back. Reversing a discharge cancels these invoices (or credits them back when payments or claims depend on them).

## Money out

| | Refund (money only) | Return (goods or services back) |
|---|---|---|
| Document | HMIS Refund | HMIS Return |
| From | unused deposit, credit note, overpayment | a submitted patient invoice |
| What moves | money | items back to stock (through the original dispense, else a receipt into the warehouse) and/or services credited |
| Partial | any amount up to what is held | items: any quantity left; services: a quantity, or part of a line's value (on a paid bill) |
| Accounting | Payment Entry *Pay* (or against the credit note) | Credit note (return against the invoice), then an HMIS Refund if *Refund the money now*, otherwise the credit stays on account |
| Approval | above *Refunds Need Approval Above* (0 = always) | above *Returns Need Approval Above* (when switched on) |

**Payout methods**: Cash, Cheque (number and date required), Bank Transfer and Card Reversal (reference required), M-Pesa (phone; paid by **B2C** when switched on, else recorded as paid by hand), Other. Money that came in as cash can go out as any of these.

## Approvals

Request types: Credit Limit, Discount, Refund, Split, Reversal, Return, Fee Waiver, Write Off. Each **HMIS Approver Rule** band (by amount and company) has:

- approvers (never the requester);
- **Auto Approve Below**: smaller amounts are approved without a person (decision recorded as *Auto Rule*);
- **Timeout** with *Escalate* (adds the *Escalate To* users and notifies them), *Approve*, *Reject* or *Wait* (checked every 5 minutes);
- **WhatsApp poll**: the approvers receive the request with tap-to-answer options. Up to 3 options show as buttons, up to 10 as a list. Options are yours: Approve, Reject, *Approve Partial* with a percent (e.g. Approve 50%), *Need Info*. Approvers can also type `APR-2026-00012 2`.

Decisions are accepted only from the approver's own mobile number (User > Mobile No) and the option ids are signed, so a reply cannot be forged or replayed for another request. Desk decisions and SMS codes keep working (HMIS IP Settings: approval by SMS / e-mail / OTP). Each request records who decided, how (Desk, SMS Code, WhatsApp, Auto Rule, Timeout) and the approved amount.

Patients approve payments themselves by entering their M-Pesa PIN on the STK prompt.

## Cashiers

**HMIS Cashier Shift**: open with a float; every Payment Entry a cashier makes (in HMIS or directly in ERPNext) is stamped with the shift; *Close shift* shows the totals by mode, asks for the counted cash and records the difference. *Cashiers Need an Open Shift* makes collections and payouts refuse without one. Report: **HMIS Collections** (date, cashier, shift, mode; receipts, payouts, net).

## OPD drugs

*OPD Drugs Billed*: **On prescription** (with the visit bill) or **On dispense** (left off the visit bill; each submitted dispense is invoiced for the quantity given, split between payer and patient).

## Connecting M-Pesa and WhatsApp

Both start in **Dry Run**: nothing leaves the server, M-Pesa confirmations are simulated at once and WhatsApp messages are only logged (HMIS Communication Log), so the whole flow can be tested.

- **M-Pesa (Daraja)**: consumer key and secret, shortcode, passkey, Paybill or Till; for refunds the B2C shortcode, initiator and security credential. Register the *Callback URL* shown in the settings (it carries a secret token). Switch *Environment* to Production and untick Dry Run.
- **WhatsApp Cloud API**: phone number ID, access token, app secret; in the Meta app set the webhook to the *Webhook URL* shown, with the *Verify Token*, and subscribe to `messages`. Untick Dry Run. Approvers need their mobile number on their user.

## Versions

On ERPNext v14 a refund of an advance (deposit balance, overpayment) is booked as a Journal Entry, because v14 refuses a Payment Entry paying a customer without a credit note; refunds against a credit note stay Payment Entries. v15 and later use Payment Entries throughout. Journal Entry refunds do not appear in the cashier shift totals on v14.
