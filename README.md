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
- **ERPNext**: pharmacy dispensing with FEFO batches via Stock Entries, insurance claim batches with remittance (Payment Entry, write-off / bill-patient Journal Entries), department cost centers, consumption-based reorder to Material Requests, revenue-by-department report.

## Install

```bash
bench get-app https://github.com/itgeektz/HMIS
bench --site <site> install-app hmis
```

Requires `erpnext`, `hrms` and `healthcare` on the same Frappe major.

## Test

```bash
pip install pytest && python -m pytest                    # engine unit tests, no bench needed
bench --site test_site set-config allow_tests true
bench --site test_site run-tests --app hmis               # integration tests
```

Status: 118 engine tests; 67 integration tests passing on **v14** (Frappe 14.101,
ERPNext 14, HRMS 14, Healthcare 14) and **v15** (Frappe 15.130, ERPNext 15.128, HRMS 15, Healthcare 15.3).
CI (`.github/workflows/ci.yml`) runs the unit tests on Python 3.10–3.14 and the
integration suite on v14, v15, v16 and develop (v17).

## Docs

- [Design and workflows](docs/DESIGN.md)
- [What changes, and how to migrate from hms_tz / regency](docs/CHANGES_AND_MIGRATION.md)

## Layout

```
hmis/engine/        pure-python rules (tokens, access, vitals, icd11, order_checks, billing, workforce, operations)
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

License: MIT
