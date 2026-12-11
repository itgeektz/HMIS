# HMIS

Global Hospital Management Information System for **Frappe / ERPNext / Healthcare v14, v15, v16 and v17**.

- **Queue tokens before registration**: patients take a token online or at a kiosk; their real place in the queue is fixed when they prove they have arrived (GPS geofence or a signed, rotating QR at the location).
- **Appointment = registration**: every appointment owns a Patient Visit that carries the token, payer, vitals, encounter and invoices.
- **Nursing vitals**: NEWS2 early-warning score, age-banded abnormal flags, SpO2/ACVPU/glucose/pain, alerts.
- **Doctor EMR single view**: history, problems (ICD-11), allergies, current visit, vitals trend, labs on one page.
- **ICD-11 diagnosis**, diagnostics and pharmacy orders with **live checks**: stock, insurance coverage, co-pay, limits, pre-auth, diagnosis-linked cover, allergies.
- **Payer correction at billing**: payer and patient invoices split automatically; uncovered lines never stay on the insurer's bill.
- **Medical record security**: care-relationship access, company authority, configurable specialty sharing groups, break-glass, append-only audit.
- **HRMS**: Employee drives clinical staff and practitioner status; shifts, approved leave and holidays decide bookability (and, optionally, nurses' access); licences/credentials block prescribing, access or appointments when expired; clinician fee share paid through payroll (Additional Salary) or Purchase Invoice.
- **Kenya DHA (switchable)**: Client Registry, SHA eligibility, claim OTP consent, preauth (incl. elective pre-visit and correct-and-resend), eClaims / ECCIF emergency, ward ⇄ ICU switching, Shared Health Record FHIR bundles, referrals, KNHTS terminology, preferred-drug lists, multi-payer with credit limits — guarded by a claim scrubber, fraud signals, maker-checker and an offline queue with circuit breaker. Every feature has its own on/off switch; a Mock HIE lets you run it end to end without credentials. See [docs/KENYA_DHA.md](docs/KENYA_DHA.md).
- **Inpatient (IPD)**: admission separate from OP registration, care team (admitting, consultant, assistants, ward doctor, referred), master-driven bed status board, transfers, housekeeping, wristbands, quick ER registration for unknown patients, a money gate on every order (advance / credit / payer cover, emergency exempt), credit and discount approvals by designated users with SMS / email / OTP (sandbox dry-run), interim bill and manual payer split, configurable nursing forms, notes with author-only amendment, one-click history, medication chart with scan and double check, IP indent / returns / ward stock, configurable discharge clearances and summary templates, bill lock, reversal and gate pass. See [docs/INPATIENT.md](docs/INPATIENT.md).
- **Doctor share**: policy layers (global → country → facility → contract) with locks and effective dates; percent or fixed shares per service, package, role and payer; team splits; referral and ordering switches; evidence gate; payable on billing, collection or billing with clawback; reason-coded rejection review (finance → management / medical → doctor accepts or disputes); holds; capped recoveries; collection fee; WHT/TDS tax rule masters with on/off switch, threshold periods (monthly, financial year …) and remittance dates; discounts marked at billing; bad debt write-off, recovery or manual review; retention; payout to HRMS payroll or supplier invoice with statements. See [docs/DOCTOR_SHARE.md](docs/DOCTOR_SHARE.md).
- **Laboratory**: separate number series for bills, samples (per branch, per day, grouped by specimen and container) and lab tests; OP counter and IPD ward collection with wristband check and handover; barcode reception with reject and recollection; test-wise statuses and bulk actions; outsourced batch; verify, release, send back and versioned amendments with co-sign; reports of selected tests. See [docs/LABORATORY.md](docs/LABORATORY.md).
- **OPD**: walk-in tokens and appointments, consultation fee at registration or on the visit bill, free follow-ups, vitals with NEWS2, consultation, visit bill and payment (Cash, M-Pesa, card), lab and pharmacy from the encounter, closing the visit; one OPD Desk screen. See [docs/OPD.md](docs/OPD.md).
- **Money**: deposits as advances, inpatient final invoices per payer and patient with deposits applied, refunds (cash, cheque, bank, card, M-Pesa B2C) and returns (stock and services, partial), M-Pesa STK push, approvals by desk, SMS code, WhatsApp poll, auto rule or timeout with escalation, cashier shifts and collections report. See [docs/FINANCE.md](docs/FINANCE.md).
- **Emergency (ER)**: arrival and unknown patients, SATS/TEWS triage (ESI and Manchester too) with re-triage log, ER board with bays and target alerts, treat-first charges, observation billed per block, disposition to invoice or emergency admission, medico-legal flag, mass-casualty registration and ER KPIs. See [docs/EMERGENCY.md](docs/EMERGENCY.md).
- **ERPNext**: pharmacy dispensing with FEFO batches via Stock Entries, insurance claim batches with remittance (Payment Entry, write-off / bill-patient Journal Entries), department cost centers, consumption-based reorder to Material Requests, revenue-by-department report.

## Install

```bash
bench get-app https://github.com/itgeektz/HMIS
bench --site <site> install-app hmis
```

Requires only `erpnext` and `hrms` on the same Frappe major. Frappe Health (the `healthcare` app) is included in HMIS; hms_tz and regency are being merged in the same way. See [docs/ABSORBED_APPS.md](docs/ABSORBED_APPS.md).

## Test

```bash
pip install pytest && python -m pytest                    # engine unit tests, no bench needed
bench --site test_site set-config allow_tests true
bench --site test_site run-tests --app hmis               # integration tests
```

Status: 208 engine tests; 102 integration tests (15 Kenya DHA against the Mock HIE, 12 inpatient, 9 doctor share)
passing on local v14 and v15 benches; GitHub CI runs them on **v14, v15, v16 and develop (v17)**
with ERPNext, HRMS and Healthcare of the same major.

## Docs

- [Design and workflows](docs/DESIGN.md)
- [What changes, and how to migrate from hms_tz / regency](docs/CHANGES_AND_MIGRATION.md)
- [Kenya DHA: switches, journey, revenue protection, fallbacks, setup](docs/KENYA_DHA.md)
- [Inpatient: flow, screens, configuration, safety rules](docs/INPATIENT.md)
- [Doctor share: policy layers, roles, states, rejections, payout](docs/DOCTOR_SHARE.md)
- [Laboratory: samples, reception, lab tests, outsourcing, amendments](docs/LABORATORY.md)
- [Outpatient department (OPD)](docs/OPD.md)
- [Money: payments, deposits, final bills, refunds, returns, approvals](docs/FINANCE.md)
- [Emergency department](docs/EMERGENCY.md)
- [Demo data for a test site](docs/DEMO.md)

## Layout

```
hmis/engine/        pure-python rules (tokens, access, vitals, icd11, order_checks, billing, workforce, operations,
                    dha_rules, multipayer, claim_scrubber, fraud, terminology, fhir_kenya, resilience)
hmis/share/         doctor share (policy, accrual, payer outcomes and reviews, payout)
hmis/ip/            inpatient services (admission, beds, billing, clinical, medication, discharge, comms)
hmis/dha/           Kenya DHA adapters (client + mock HIE, outbox, service, journey, payers, events, api)
hmis/hr/            HRMS adapters (staff sync, roster, credentials, fee share)
hmis/ops/           ERPNext adapters (dispensing, claims, accounting, procurement)
hmis/api/           whitelisted endpoints (token, visit, emr, orders, billing, icd11, vitals)
hmis/events/        doc event handlers on core doctypes
hmis/permissions.py record-level access hooks
hmis/compat.py      v14–v17 shims
hmis/<module>/      doctypes and pages
tests/unit/         engine tests (pytest)
hmis/tests/         Frappe integration tests
```

License: GPL-3.0-only (see license.txt and NOTICE.md)

## HMIS workspace

The **HMIS** workspace (`/app/hmis`) is generated from the code on every install and `bench migrate` (`hmis/setup/workspace.py`): every HMIS doctype, page and report is found from the metadata and placed on a card by its module, so a new module or doctype appears after the next migrate without editing the workspace. Desks and boards (OPD Desk, ER Board, Bed Board, lab pages ...) are shortcuts; configuration doctypes go to "... Setup" cards, single settings to Settings, logs to Logs and Audit. Users see only what their roles allow. A test fails CI if anything is missing.

To place a new module or move a doctype, edit `CARDS`, `MOVE` or `EXTRA` in that file. To keep hand edits, untick HMIS Settings > *Keep HMIS Workspace in Sync*; *Rebuild HMIS Workspace* on HMIS Settings rebuilds it on demand.
