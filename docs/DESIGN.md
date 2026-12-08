# HMIS — Global Design

A country-neutral Hospital Management Information System built as a Frappe app
(`hmis`) on top of ERPNext and the Healthcare app. One code base runs on
Frappe/ERPNext **v14, v15, v16 and v17 (develop)**.

Tanzania-specific integrations (NHIF, VFD, MTUHA) stay in `hms_tz` and plug in
as payer/regulatory adapters; nothing in `hmis` assumes a country, insurer or
hospital name.

---

## 1. Design principles

| Principle | How it shows up |
|---|---|
| Global entity, local configuration | Companies = facilities. Warehouses, price lists, payers, record authorities, service points are all configured per company — never hard-coded (contrast: `regency` hard-codes three company names and warehouses). |
| Version independence | Business rules live in `hmis/engine/` (pure Python, no Frappe import). Frappe-facing code only uses APIs present in v14–v17; anything else goes through `hmis/compat.py`. Fields on core doctypes are added as Custom Fields only if the doctype exists. |
| Safety and money rules are testable | Every clinical/financial decision (queue order, geofence, QR, access, NEWS2, ICD-11, coverage, payer split) is a pure function with unit tests that run in under a second. |
| Least privilege for medical records | Access is decided per record by care relationship, not by role alone. Every read of a protected record is audited. |
| Warn the doctor, correct at billing | The doctor sees stock, coverage and safety issues while prescribing; billing re-checks and moves anything the payer will not pay to the patient automatically. |

## 2. Module map

| Module | DocTypes / pages | Purpose |
|---|---|---|
| HMIS Setup | HMIS Settings, HMIS Company Settings, HMIS Clinical Staff | Global switches, per-facility warehouses and record authority, staff ↔ company/department scope |
| Patient Flow | HMIS Service Point, HMIS Queue Token, Patient Visit, *Queue Board* page, `/hmis-checkin` web page | Pre-registration tokens, geo/QR check-in, queue, visit hub |
| Clinical | HMIS Encounter Diagnosis (ICD-11), HMIS Patient Allergy, *Patient EMR* page | Diagnosis coding, allergies, doctor's single view |
| Records Security | Specialty Sharing Group, Medical Record Access Grant, Medical Record Access Log | Configurable specialty sharing, break-glass, approvals, audit |
| Revenue Cycle | HMIS Payer Plan (+ HMIS Coverage Rule), HMIS Patient Policy | Insurer/corporate rules, policy validity, payer split |
| Workforce (HRMS) | HMIS Credential Type, HMIS Staff Credential (on Employee), HMIS Fee Share Rule, HMIS Fee Share Entry | Staff sync, roster, credentials, fee sharing |
| Operations (ERPNext) | HMIS Dispense, HMIS Claim Batch, HMIS Rejection Reason, HMIS Revenue by Department report | Dispensing, claims, department accounting, reorder |

Core Healthcare doctypes reused unchanged: Patient, Patient Appointment, Vital
Signs, Patient Encounter (+ Drug/Lab/Procedure prescriptions), Lab Test,
Healthcare Practitioner, Medical Department, Medical Code (ICD-11 standard).

## 3. End-to-end OPD workflow

```
 Patient (phone / kiosk)          Front desk                 Nurse                Doctor                   Billing
 ───────────────────────          ──────────                 ─────                ──────                   ───────
 1 Take token (online/kiosk) ──▶ HMIS Queue Token: Issued
   provisional time shown
 2 Arrive: scan wall QR
   or "I'm here" (GPS) ────────▶ Checked In  (real queue
                                  place assigned now)
                               3 Register / find patient
                                  ─▶ Patient + Patient Visit
                                  token: Awaiting Vitals
                                                           4 Vital Signs ─▶ NEWS2,
                                                             flags; visit ▶ Ready
                                                             (NEWS2 ≥ 5 alert)
                                                                                 5 Call next ─▶ In Consultation
                                                                                   Patient EMR single view
                                                                                 6 Encounter: ICD-11 dx,
                                                                                   labs/imaging/procedures,
                                                                                   prescriptions
                                                                                   ◀─ live checks: stock,
                                                                                      coverage, allergy,
                                                                                      limits, pre-auth
                                                                                 7 Submit (blocks if a
                                                                                   blocking issue has no
                                                                                   override reason)
                                                                                                         8 Split invoices:
                                                                                                           payer + patient
                                                                                                           payer correction
                                                                                                           on any edit
```

### 3.1 Token before registration (Patient Flow)

* A token is created **before** the patient exists in the system — from the
  public `/hmis-checkin?sp=<service point>` page, a kiosk, SMS gateway or desk.
  It holds only a mobile number and a name.
* Remote tokens get a **provisional time** (people ahead × average service
  time ÷ counters). It is indicative only.
* The token is **converted to a real queue place at proof of presence**:
  * **Geo**: phone GPS within the service-point geofence (radius + capped
    accuracy tolerance; fixes worse than the configured accuracy are rejected).
  * **QR**: the wall display shows a QR whose payload is HMAC-signed with the
    service point secret, bound to the date and an optional rotation window
    (e.g. every 30 min), so screenshots cannot be reused.
  * **Desk**: staff check-in.
* Queue order: triage level first (1 = immediate), then effective arrival time.
  Appointment holders arriving within the grace window keep their booked slot;
  late ones queue by arrival; priority groups get a configurable credit.
* Registration attaches an existing or new Patient and opens the Patient Visit;
  the token then follows the visit (Awaiting Vitals → Ready → In Consultation →
  Completed). Stale tokens expire; tokens left from earlier days become No Show.
* Guest endpoints are rate-limited and need the token's random access key.

### 3.2 Appointment and consultation registration together

Every Patient Appointment owns exactly one **Patient Visit** (the consultation
registration). `book_appointment_with_registration` creates both in one call
(visit = *Booked*, payer and policy captured at booking). On the day,
*Check In* on the appointment issues the token and registers the visit in one
click. Cancelling the appointment cancels the visit; rescheduling updates it.
Walk-ins get a visit at registration. The visit is the hub that links token,
appointment, vitals, encounter, payer, invoices.

### 3.3 Nursing vitals

Custom fields add SpO2, oxygen, ACVPU consciousness, glucose and pain to core
Vital Signs. On save: BMI and BP text are derived, **NEWS2** (RCP 2017, adults
≥ 16) and **age-banded abnormal flags** (configurable ranges) are computed.
On submit the visit moves to *Ready for Consultation*, and a realtime alert is
published when NEWS2 ≥ threshold. Temperature in °F is auto-detected.

### 3.4 Doctor EMR — single view

`Patient EMR` page (`/app/hmis-patient-emr/<patient>`) shows on one screen:
demographics, coded allergies, active problems (ICD-11), the current visit and
payer, latest vitals and a trend chart (pulse, systolic, RR, NEWS2), encounter
timeline with diagnoses, prescriptions, labs and procedures, and lab results.
Each row is filtered through the access engine; the doctor sees how many
records are hidden and can request access or use emergency access.

### 3.5 Diagnosis, diagnostics, pharmacy

* **ICD-11** diagnoses in a child table on the encounter: syntax validated
  (stem codes, extension codes, post-coordination clusters with `&` and `/`),
  chapter derived, exactly one primary, required on submit (configurable).
  Lookup searches local *Medical Code* (standard "ICD-11", importable from the
  WHO tabulation file) and falls back to the WHO ICD API.
* Sensitive chapters/prefixes (default `1C6` HIV, `6` mental health, `H` sexual
  health) automatically mark the encounter *restricted*.
* Diagnostics and pharmacy use the core prescription tables (and hms_tz's
  radiology table when present). Every row gets: payer decision, check status,
  patient-pays flag, pre-auth number and override reason.
* Dispense quantity: core Drug Prescription has no quantity field (v14/v15).
  HMIS uses, in order, its own *Dispense Qty* override, hms_tz's `quantity`,
  then Healthcare's `DrugPrescription.get_quantity()` (dosage strength ×
  duration ÷ interval), so stock and billing use the real quantity.

### 3.6 Order checks (warn the doctor)

For each order line the engine evaluates:

| Check | Source | Effect |
|---|---|---|
| Stock | `Bin.actual_qty` in the dispensing warehouse (encounter override → IPD / OPD insurance / OPD cash per company) | warn or block (setting) |
| Coverage | Payer plan in *Inclusion* or *Exclusion* mode; rule precedence Item > Item Group > Order Type | line payer = Insurance / Split / Patient |
| Co-insurance / co-pay | plan default or rule | Split |
| Eligibility | min/max age, gender | Patient |
| Diagnosis-linked cover | rule requires ICD-11 prefix (e.g. `5A1` for diabetes drugs) | Patient until coded |
| Limits | max qty per visit, once every N days, max claims per year (from posted payer invoices) | Patient / warning |
| Pre-authorisation | rule or whole plan | warning (or move to patient at billing) |
| Policy validity | active, dates | Patient |
| Allergy | coded allergies vs item code, generic, item group | block (override with reason) |
| Duplicate | same item twice in encounter | warning |

Results appear inline as the doctor types (debounced API call) and on save.
Blocking issues stop submission until fixed or an override reason is entered;
overrides are kept on the row.

### 3.7 Billing and payer correction

`make_split_invoices(visit)` re-runs the checks and produces two draft Sales
Invoices: **payer** (customer = insurer, `hmis_payer_role = Payer`) and
**patient**. The split applies coverage %, co-pay, quantity caps, missing
pre-auth (configurable) and the **remaining benefit limit** (visit and annual);
totals are conserved to the cent. If a user later edits a payer invoice and
adds something the plan does not cover, validation moves those lines to a
patient invoice automatically (or blocks submission if auto-correct is off).

## 3.8 Workforce (HRMS)

| Capability | How it works |
|---|---|
| Staff master | **Employee** is the source of truth. Custom fields: Clinical Staff Type, Medical Department (or mapped from the HR Department), linked Practitioner, Licences & Credentials table. Saving an Employee upserts *HMIS Clinical Staff* (company + department scope) and keeps the practitioner Active/Inactive; an employee who leaves loses access and open grants are revoked. |
| Roster & availability | HRMS Shift Assignments (incl. overnight shifts), approved Leave Applications (incl. half days) and the employee/company Holiday List. Appointments are blocked during leave/holidays and, optionally, outside shifts. Approving leave flags already-booked appointments *Needs Rescheduling* and gives the front desk a ToDo. |
| Shift-bound access (optional) | Nurses and allied staff see their departments' patients only while on shift; doctors keep care-relationship access. |
| Credentials | Credential Types (seeded: Medical Practising Licence, Nursing Licence, Pharmacy Licence, BLS) define who needs them, warning window, grace days, and what an expired/missing one blocks: **Prescribing** (encounter submit), **Record Access** (clinical scope removed), **Appointments** (booking). Daily reminders to HR and the employee. |
| Fee sharing | Fee Share Rules by company, practitioner, department, item/item group/order type; % and/or fixed per unit; *Billed* or *Collected* basis; priority. Shares accrue when a visit invoice is submitted, reverse on cancel (negative entry if already paid). `run_payout` creates one **Additional Salary** per employee (component *Clinician Fee Share*) and one draft **Purchase Invoice** per visiting practitioner's supplier. |

## 3.9 Operations (ERPNext)

| Capability | How it works |
|---|---|
| Pharmacy dispensing | Submitting an encounter with drugs creates an *HMIS Dispense* worklist entry for the right warehouse and department cost center. Batch items are split across batches **first-expiry-first-out**, skipping expired and short-dated batches (minimum shelf life setting). Submit checks stock, allows partial dispensing (configurable) and posts a **Stock Entry (Material Issue)**; returns post a Material Receipt. Billing stays on the non-stock payer/patient invoices, so stock and revenue are never double counted. |
| Insurance claims | *HMIS Claim Batch* per payer and period pulls unclaimed payer invoices, is marked submitted with the payer's reference, then settled from the remittance (line-by-line or lump sum allocated oldest first). Paid amounts → one **Payment Entry**; rejections follow the *HMIS Rejection Reason* action: **Write Off** (Journal Entry to the claim write-off account), **Bill Patient** (Journal Entry moving the receivable from payer to patient) or **Resubmit** (stays open for the next batch). Posting is idempotent. |
| Department accounting | HMIS Company Settings maps each medical department to a cost center (and optional income account). Visit invoices, dispensing stock entries and claim journal entries carry it. Report **HMIS Revenue by Department**: payer vs patient revenue, visits, clinician fee share and net contribution. |
| Procurement | Daily (optional) or on demand: consumption over the look-back window, lead time, safety stock and cover days (or the item's warehouse reorder level) produce **Material Request** drafts for the pharmacy warehouses, rounded to the item's minimum order qty and net of open orders. |

## 3.10 Kenya DHA (optional, switchable)

The `Kenya DHA` module connects visits to the Kenyan HIE: Client Registry, SHA eligibility and eClaims
(SHIF / PMF / ECCIF), the Shared Health Record and referrals. The Patient Visit shows two lanes — the SHA
claim and the SHR record — each with its own consent, owner and deadline. Rules live in pure-Python engines
(`dha_rules`, `multipayer`, `claim_scrubber`, `fraud`, `terminology`, `fhir_kenya`, `resilience`); Frappe
adapters in `hmis/dha/`. Every behaviour checks its switch in DHA Settings. Revenue protection: scrubber
with amount at risk, fraud signals with a review gate, maker-checker on reviews, overrides, mappings, drug
lists and credit increases. Fallbacks: offline registration with reconciliation, cached licence checks,
a durable outbox with deadline-ordered retries and a circuit breaker; emergency care and clinical sign-off are
never blocked. Full details: [KENYA_DHA.md](KENYA_DHA.md).

## 3.11 Inpatient (IPD)

One **HMIS Admission** owns the stay: bed, care team, orders, charges and discharge. Rules are in
`hmis/engine/inpatient.py` (bed state machine, room-charge days, automatic charges, money gate, approver bands,
medication-chart slots, return balance, note amendment, summary rights, clearances, gate pass, reversal window);
services are in `hmis/ip/`. Every order passes a money gate before it reaches its department. Approvals go to
designated users by SMS, email or OTP (sandbox dry run by default). Details: [INPATIENT.md](INPATIENT.md).

## 3.12 Doctor share

Share lines are a ledger: Accrued → Payable → Paid, plus Held and Adjusted. Paid lines are never edited; corrections are
adjustment lines. Rules and policy resolution are in `hmis/engine/doctor_share.py` (policy layers with locks and effective
dates, rule specificity, team splits, realisation, short-payment deltas, capped recoveries, tax, retention); services are in
`hmis/share/`. Details: [DOCTOR_SHARE.md](DOCTOR_SHARE.md).

## 4. Medical record security

Protected doctypes (default: Patient Encounter, Vital Signs, Lab Test,
Clinical Procedure, Patient Medical Record, Inpatient Record, Patient Visit,
Therapy Session, Patient Assessment, Radiology Examination, Sample Collection)
are checked by `has_permission` (document) and `permission_query_conditions`
(lists, reports, links) — both derived from the same engine so they never
disagree.

Decision order (first match wins):

1. Administrator / System Manager → allow
2. Record company not in the user's companies → **deny** (unless a cross-company grant)
3. User is a **Record Authority** of that company (HMIS Company Settings) → allow
4. Active **grant** for the patient (approved request or break-glass) → allow
5. User authored the record / is its practitioner → allow
6. Record is **restricted** (restricted patient or sensitive diagnosis) → deny, except sharing groups flagged *include restricted*
7. **Care relationship**: visit/appointment with this user's practitioner within N days, an open visit in the user's department, or an active admission → allow
8. Same department (configurable) → allow
9. **Specialty Sharing Group**: user and record departments in the same group, for that doctype, in that company → allow
10. Otherwise deny

**Healthcare's practitioner User Permission.** Healthcare creates a User
Permission tying each practitioner's user to their own *Healthcare
Practitioner* record and applying it to **all** doctypes. Because encounters,
lab tests and vitals link a practitioner, that alone hides every record written
by another practitioner, which would silently defeat care relationships,
sharing groups and break-glass. While enforcement is on, HMIS narrows that
permission to the *Healthcare Practitioner* doctype only (on install, migrate,
practitioner save and settings save) and makes the decision itself.

**Calendar cancellations.** Healthcare cancels appointments from the calendar
through `update_status`, a raw `set_value` that fires no document events; HMIS
overrides that whitelisted method so the Patient Visit follows.

Company scope comes from *HMIS Clinical Staff* (or User Permissions on Company).
Departments come from Clinical Staff and the linked practitioner. Per doctype
*bypass roles* exist for operational lists (e.g. front desk sees all Patient
Visits of its companies, not their clinical content).

**Break-glass**: clinicians can open a record immediately with a written reason
(≥ 15 chars); access lasts N hours, is logged as *Break Glass*, and the
company's record authority is emailed. **Standard requests** create a grant in
*Requested* state and a ToDo for the authority; users cannot approve their own.
**Audit**: every form load of a protected record and every EMR view writes an
append-only *Medical Record Access Log* (user, patient, document, rule, IP).

## 5. Frappe v14–v17 compatibility strategy

| Concern | Approach |
|---|---|
| Python 3.10 (v14) … 3.14 (v16+) | 3.10 syntax only; CI unit tests on 3.10–3.14 |
| Test base class moved (`FrappeTestCase` → `IntegrationTestCase`) | `compat.get_test_base()` |
| Permission hook signatures gained `debug` / `doctype` kwargs | hooks accept `**kwargs`; always return explicit `True/False` |
| Healthcare field differences (e.g. `drug_code` Item vs Medication, radiology only in hms_tz) | `constants.ORDER_TABLES` + `resolve_item()` probe doctypes/fields at runtime |
| Healthcare v16 code model (Code System / Code Value replace Medical Code) | `hmis.api.icd11.store()` picks whichever exists |
| Healthcare v16 mandatory `appointment_type` on encounters; v15+ on appointments | set by the visit/booking APIs |
| HRMS v16 Holiday List Assignment (replaces Employee/Company holiday list) | roster uses ERPNext's resolver, which honours the HRMS override |
| Single-doctype defaults not applied on upgrade | `backfill_single_defaults()` on install/migrate |
| Doctypes missing on some versions | custom fields and protected doctypes are created only if the doctype exists |
| Rate limiter availability | `compat.rate_limit` no-ops if absent |
| Packaging | PEP 621 `pyproject.toml` with setuptools (works with bench on all versions); `required_apps` honoured on v15+ |
| Desk UI | plain `frappe.ui.form.on`, `frappe.ui.Dialog`, `frappe.Chart`, standard Pages — available in all four majors |

## 6. Test strategy

| Layer | Where | Runs |
|---|---|---|
| Engine unit tests (118 tests) | `tests/unit/` | `pytest` anywhere, no bench; CI on Python 3.10–3.14 |
| Integration tests (67) — passing in GitHub CI on v14, v15, v16 and develop (v17), each with ERPNext + HRMS + Healthcare of the same major | `hmis/tests/` | `bench --site test_site run-tests --app hmis`; CI matrix v14, v15, v16, develop(v17, allowed to fail) |
| Migration idempotency | CI | `bench migrate` after tests |

Integration coverage: token issue/geo/QR/forged QR/access key/registration/
transitions/expiry; record access (author, department, sharing group by
doctype, other company, care relationship, restricted patient, break-glass,
authority approval, list view = form check, append-only log); vitals → NEWS2 →
visit; BMI/BP; ICD-11 validation, primary, chapter, sensitivity, required on
submit; order checks payer + stock; inclusion plan; allergy block + override;
appointment ⇄ visit (incl. calendar cancel/reopen); plan validation; payer
invoice correction; split totals; EMR view with hidden-record count and audit;
live order-check endpoint; call-next ordering; real payer + patient invoices.
