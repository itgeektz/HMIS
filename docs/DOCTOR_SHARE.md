# Doctor share

Each doctor-share rule answers four questions: what amount, what rate, what is deducted, and what event makes it payable. Nothing is hard-coded. The 80%, 3% and 5% figures below are examples only; every value is set per facility, and where needed per doctor, service and payer.

## Worked example

A procedure is billed at KSh 10,000 and the share rule is 80%:

| Step | Amount (KSh) |
|---|---|
| Doctor share at 80% | 8,000 |
| Collection fee, 3% of the share (hospital's charge for billing and collecting) | −240 |
| Withholding tax, 5% of the share | −400 |
| **Net to doctor** | **7,360** (92% of the share) |

## Policy layers

Settings resolve from the general to the specific: **Global → Country → Facility → Contract**, then the service or package rule.

- A lower layer overrides a switch unless a higher layer locked it. For example, the Kenya pack locks the WHT rates.
- Every policy has an *effective from* date. A share line keeps the switches it was calculated under (they are stored on the line), so a policy change applies to new bills only.
- Seeded packs:
  - **Global defaults:** neutral, evidence required, joint rejection panel.
  - **Kenya:** WHT 5% resident and 20% non-resident (locked); cash and SHA on collection; private insurers and corporates on billing with clawback; 30% clawback cap; 5% retention while on notice, released after 6 months.
  - **India:** TDS 10%.
- Add a **Facility** policy per site for its business model, and an **HMIS Doctor Contract** per doctor. The contract holds:
  - engagement type: Visiting, Full-time Consultant, Employee or Resident
  - tax residency and tax PIN
  - contract status: Active, On Notice or Exited
  - any switch overrides for this doctor
  - the mutual agreement: the doctor, finance, management and the medical team

| Switch | Values |
|---|---|
| Share base | Item, whole bill or package (default per facility; set per rule) |
| Share value | Percent of the eligible amount, or a fixed amount per unit (required for packages) |
| Professional-fee part | Eligible % per rule, so implants and consumables can be left out |
| Referral share | Off, percent or fixed (the referrer is always recorded) |
| Ordering share | Off, percent or fixed, for the order kinds listed (Lab, Radiology, Medication) |
| Discount | Reduces the doctor's base: all discounts, **marked at billing**, or none. "Marked at billing" uses the *Discount Adjusts Doctor Share* tick on the Sales Invoice (whole bill or per line) and on inpatient discount approvals |
| Team split | Percent of the fee, percent of the lead's fee, or fixed per role; an absent role's part goes to the hospital or the lead |
| Supervised resident's work | Paid to the supervisor, the hospital or the performer |
| Payable trigger | Billing, collection, or billing with clawback, per payer type: cash, insurer, SHA, corporate |
| Evidence | No signed operation note, authorised result or signed ward-round note, no share |
| Collection fee | None, cash only, insurance only or both, at a rate (can be 0) |
| Tax | Link to an **HMIS Share Tax Rule** master (see below); simple inline rates remain as a fallback |
| Retention | Percent kept back (and a separate percent while on notice), released after N months or at exit |
| Clawback | On or off; cap per payout; dispute window in days; no recovery older than N months |
| Rejection decision | Single approver or joint panel (management and the medical team) |
| Bad debt | After N days unpaid: **Write off** (hospital bears it), **Recover automatically** (recover the doctor's paid share), or **Review manually** (opens a Bad Debt review). Billing can also raise one by hand at any time |
| Hold and release | Roles allowed to hold and release share (default *HMIS Share Approver*) |

## Tax rules (WHT, TDS)

An **HMIS Share Tax Rule** holds, per country and effective date:

- an on/off switch, resident and non-resident rates, a no-PIN/PAN rate, and whether employees are skipped (payroll taxes them)
- the threshold amount and **period**: per payment, monthly, quarterly, financial year (with a configurable start month) or calendar year
- the threshold basis: *whole amount once crossed* (earlier payments in the period are caught up) or *excess over threshold*
- remittance period and day, certificate frequency, liability account, and whether the tax is an advance (claimable) or final tax

Each payout works out tax on the period-to-date total for the doctor, less tax already withheld in the period, and stores the period, rate and **remittance due date** on the doctor's row. A lower-deduction certificate rate and validity date can be set on the doctor's contract.

Seeded rules (check them with your tax adviser):

| | Kenya WHT, professional fees | India TDS 194J, professional fees |
|---|---|---|
| Rates | 5% resident, 20% non-resident | 10%; 20% without PAN |
| Threshold | Resident fees of KSh 24,000 or less in a **month** are exempt | Rs 50,000 per **financial year** (April–March) |
| Remit by | 20th of the following month | 7th of the following month |
| Certificates | Monthly | Quarterly (Form 16A) |
| Treatment | Advance tax for residents, final for non-residents | Advance tax; section 393(1) applies from 1 April 2026 |

## Who gets paid: roles on every bill line

| Role | Taken from |
|---|---|
| Performing | The procedure team on Clinical Procedure (surgeon, anaesthetist, assistant…): the doctor who performed, not the one who booked. Otherwise the line's performing doctor, or the visit doctor for a consultation |
| Attending | The doctor on the ward-round note. A signed note bills one ward visit per doctor per day (`HMIS IP Settings → Ward round item`), even when the visit is included in a package |
| Authorising | "Authorised by" on the lab or radiology result |
| Ordering | The ordering doctor on the order or prescription |
| Referring | "Referred by" on the visit or admission, with the referral source |

Sources: OP invoices accrue when the Sales Invoice is submitted; IP bills accrue when the bill is locked. Each payer's portion of a line becomes its own share line, so a co-pay follows the cash trigger and the rest follows the payer's trigger.

## Share line states

**Accrued** (waiting for money or evidence) → **Payable** → **Paid** (in a payout run)

- **Held:** stopped by an authorised user, with a reason. Release records who released it and when.
- **Adjusted / Reversed:** the bill was cancelled or refunded. An unpaid line is reversed. A paid line is never edited: a negative adjustment line is recovered from the next payout.
- **Paid on billing before the payer paid:** flagged on the line, so its age is visible.

## Payer outcomes and the rejection review

The reason codes are the same **HMIS Rejection Reason** master used for claims. Each reason has a claim action (resubmit, write off, bill patient) and a **cause** (hospital or doctor), so one list drives both the claim follow-up and the doctor-share decision.


Record a payer's result with **Doctor Share → Record payer outcome**:

- **Paid:** realises collection-basis lines in proportion to the money received. A successful appeal re-releases any earlier recovery.
- **Rejected or short-paid** (with a reason code) opens an **HMIS Share Review**:
  1. Finance proposes the reason code.
  2. Management confirms; the medical team also confirms when the policy sets a joint panel. The person who proposed cannot confirm.
  3. A **hospital-caused** reason (late submission, missing form, member not verified, scheme limit, billing error) is absorbed by the hospital. Nothing is deducted.
  4. A **doctor-caused** reason (no or expired pre-auth owned by the doctor, unsigned notes, not justified, not as documented) notifies the doctor by SMS, email or in-app message. The doctor can accept or dispute within the window.
  5. An accepted or time-expired decision creates the adjustment. A dispute goes back to the panel, which decides whether the hospital absorbs it or a new reason is proposed.
  6. For collection-basis lines not yet paid, the share follows what the payer approved. Billing-basis lines get a recovery line.
- **Move to cash:** when a rejected portion is paid by the patient, the insurance accrual is reversed and the share re-triggers on cash.

## Payout run

Payable lines − recoveries (capped; the rest carried forward) − collection fee − tax − retention + retention released = **net**.

- **Prepare:** creates a draft per doctor. Held doctors are listed but not paid.
- **Approve:** by someone other than the preparer.
- **Post:** creates an HRMS Additional Salary for employees, or a Purchase Invoice for visiting doctors, with withholding tax deducted when an account is set on the facility policy.
- **Statement:** the *HMIS Share Statement* print shows each patient, service, payer and status, and the reason for every negative line.

## Migration from v1.3

Old *HMIS Fee Share Rule* and *HMIS Fee Share Entry* records are converted to share rules and share lines by `hmis.patches.v1_4.doctor_share`; the old doctypes remain read-only for history.
