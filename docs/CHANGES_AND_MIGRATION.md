# What changes, and how to move existing sites

This app is designed to sit **beside** `healthcare` (your fork) and `hms_tz`,
not to replace them on day one. You can switch features on per site.

## 1. Findings in the current repos

| Repo | Finding | Consequence |
|---|---|---|
| `regency_p` | Warehouses hard-coded per company name in `api/patient_encounter.py` (`"Regency Medical Centre HQ"` → `"A Block Ground Floor Cash Pharmacy - RMCHQ"` …) and throws for any other company | Cannot be reused by another hospital or a new branch without code changes |
| `hms_tz_p` | No `has_permission` / `permission_query_conditions` hooks; any user with the Physician role can open every encounter in every company | No medical-record confidentiality between departments or facilities; no audit of reads |
| `hms_tz_p` | Stock check reads the latest `Stock Ledger Entry.qty_after_transaction` per item/warehouse | Slow on large ledgers and wrong after back-dated entries; `Bin.actual_qty` is the source of truth |
| `hms_tz_p` | Coverage logic is tied to NHIF/insurance doctypes (`Healthcare Insurance Coverage Plan`, `Healthcare Service Insurance Coverage`) and spread through a 2,500-line `patient_encounter.py` | Hard to test, hard to apply to non-Tanzanian payers, and not version-portable |
| `hms_tz_p` | Diagnosis uses free `Diagnosis` codes (ICD-10 era) | No ICD-11 validation or post-coordination |
| `hms_tz_p` | Vital Signs submit auto-creates the encounter; no early-warning score | Deteriorating patients are not flagged |
| `hms_tz_p` | No token before registration; appointments and visits are separate flows with scheduler clean-ups | Queues are unmanaged; appointment ⇄ registration can drift |
| `healthcare` fork | Version 14.0.2 base; its Patient Encounter JSON links hms_tz doctypes (`Healthcare Insurance Company`, `Encounter Category`, `Healthcare Package Order`) and company creation calls into hms_tz | The fork cannot be installed or have its schema changed without hms_tz **and** csf_tz present. Keep it only for existing v14 sites; for new or v15+ sites use upstream healthcare |
| `hms_tz_p` | `requirements.txt` lists `frappe`, `erpnext`, `healthcare` as pip requirements (no trailing newline) | `pip install -e apps/hms_tz` pulls a PyPI "frappe" over the bench's own and breaks the bench. Empty that file (bench installs those apps) |
| Healthcare (all) | Creates a User Permission tying each practitioner user to their own Practitioner record **for all doctypes** | Doctors can only list/open records they authored; HMIS narrows it to the Practitioner doctype when record access is enforced |
| Healthcare (all) | Drug Prescription has no quantity field | HMIS uses its own *Dispense Qty* override or Healthcare's `get_quantity()` |

## 2. What the new `hmis` app adds (no edits to the other repos required)

* Patient flow: Service Points, Queue Tokens (pre-registration, geo/QR check-in), Patient Visit hub, Queue Board, public check-in page
* Records security: care-relationship access engine on 11 clinical doctypes, Specialty Sharing Groups, break-glass, authority approvals, append-only audit
* Clinical: ICD-11 diagnoses table, coded allergies, NEWS2 + abnormal flags on vitals, Patient EMR single view
* Revenue cycle: Payer Plans with rules (coverage %, co-pay, exclusions, age/gender, ICD-11-linked cover, frequency/annual/qty limits, pre-auth), Patient Policies, payer/patient split invoices and automatic payer correction
* Per-company configuration (warehouses, price list, record authority)

All additions to core doctypes are Custom Fields prefixed `hmis_`.

## 3. Changes recommended in the existing repos

These keep `hms_tz`/`regency` working alongside `hmis` and remove duplication.

### Replacing hms_tz / regency features with ERPNext + HRMS equivalents

| Today (hms_tz / regency) | With HMIS on ERPNext + HRMS |
|---|---|
| `Visiting Comission`, `VC Insurance Rate`, `VC Cash Rate` | HMIS Fee Share Rules → Additional Salary (employees) or Purchase Invoice (visiting doctors) |
| Pharmacy via Delivery Note from encounter, hard-coded warehouses | HMIS Dispense → Stock Entry with FEFO batches, warehouses per company, department cost center |
| `NHIF Patient Claim`, `NHIF Claim Reconciliation` (NHIF-specific) | Keep for NHIF; other payers use HMIS Claim Batch with Payment Entry and Journal Entry settlement |
| `Practitioner Availability` (separate calendar) | HRMS Shift Assignment, Leave Application, Holiday List |
| No licence tracking | HMIS Credential Types on Employee, enforced on prescribing / access / booking |

### `regency_p`
1. Replace the hard-coded company → warehouse `if/elif` in `regency/regency/api/patient_encounter.py::create_sales_order` with:
   ```python
   from hmis.utils.orders import warehouse_for
   warehouse = warehouse_for(doc) or frappe.throw(_("Set pharmacy warehouses in HMIS Company Settings for {0}").format(doc.company))
   ```
   and enter the three warehouses in **HMIS Company Settings** for each Regency company.
2. When the site uses `hmis` billing, disable `regency`'s Sales Order creation for insurance encounters (`on_submit` hook) to avoid double billing — `hmis.api.billing.make_split_invoices` produces the payer and patient invoices.

### `hms_tz_p`
1. **Stock check**: in `nhif/api/patient_encounter.py::get_stock_availability` replace the SLE query with `frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty") or 0`.
2. **Vitals → encounter**: keep `Vital Signs.on_submit → make_encounter` if you want automatic encounters; `hmis` only updates the visit and does not create encounters, so both can run. If you prefer the doctor to start the encounter from the queue, remove that hook.
3. **Coverage**: keep NHIF-specific behaviour (folio, claims, authorization numbers) in `hms_tz`. For other payers, run the migration below so their rules live in HMIS Payer Plans. To avoid two sets of coverage pop-ups on the same encounter, skip the generic part of `on_submit_validation` (the "NOT COVERED" loop) when the visit's payer plan is an HMIS plan, e.g. `if doc.get("hmis_visit") and frappe.db.get_value("Patient Visit", doc.hmis_visit, "payer_plan"): return` before that loop, and leave NHIF plans on the existing path.
4. **Diagnosis**: start capturing ICD-11 in *ICD-11 Diagnoses*; for NHIF claims that still need ICD-10, keep the existing `Codification Table` until NHIF accepts ICD-11.
5. Empty `requirements.txt` (bench installs frappe/erpnext/healthcare; listing them makes pip replace the bench's frappe).
6. Delete committed backup files (`patient_encounter.py.backup_20260209_163235`, `patient_appointment_2.py`) from the repo.

### `healthcare` fork
No code change required. For v15/v16/v17 sites use the upstream healthcare branch matching the Frappe major; keep your fork for v14 sites.

## 4. Migrating an existing hms_tz site

```bash
# 1. install
bench get-app https://github.com/itgeektz/HMIS
bench --site <site> install-app hmis           # creates roles, custom fields, defaults

# 2. configure (desk)
#    HMIS Settings:       turn on/off enforcement, severities, ICD-11 requirement
#    HMIS Company Settings: warehouses, price list, record authority users (per company)
#    HMIS Clinical Staff:  one row per clinician/nurse with companies + departments
#    Specialty Sharing Group: e.g. Cardiology + Nephrology share encounters & labs
#    HMIS Service Point:   per reception/OPD with lat/long + radius

# 3. move payer data (dry run first)
bench --site <site> execute hmis.setup.migrate_hms_tz.run --kwargs "{'dry_run': 1}"
bench --site <site> execute hmis.setup.migrate_hms_tz.run

# 4. HRMS: set Clinical Staff Type / Medical Department / credentials on each clinical Employee,
#    link Healthcare Practitioner.employee; existing employees are synced by the v1.1 patch.
#    Optional: Fee Share Rules, Shift Assignments, HMIS Settings > Workforce switches.
# 5. ERPNext: in HMIS Company Settings map departments to cost centers and set the claim write-off account.

# 6. load ICD-11 (WHO "LinearizationMiniOutput-MMS-en.txt", tab separated)
bench --site <site> execute hmis.api.icd11.import_csv --kwargs "{'path': '/path/to/file.txt'}"
```

**Roll-out tip:** set *Enforce record access* off for the first week. The
audit log still records every read, so you can see who would have been denied
and build the Clinical Staff and Sharing Group setup before switching it on.

### Kenya sites (v1.2): DHA

`bench migrate` runs `hmis.patches.v1_2.kenya_dha`: adds the *HMIS Claims Reviewer* role, the practitioner
(cadre, regulator, registration number, licence) and patient (ID type/number, CR ID, deceased) fields, seeds
a starter SHA intervention list and fills DHA Settings defaults with **Enabled = off**. Nothing changes for
non-Kenyan sites. To start: DHA Settings → Environment *Mock*, switch on the features you need and follow
the setup checklist in [KENYA_DHA.md](KENYA_DHA.md#6-setup-checklist). Existing hms_tz NHIF/SHA data is not
migrated automatically; open claims should be finished in the old system.

### Inpatient (v1.3)

`bench migrate` runs `hmis.patches.v1_3.inpatient`. It adds the *HMIS Housekeeping* and *HMIS Security* roles; custom fields on
Healthcare Service Unit (bed status, admission, station, bed gender, isolation), Patient (unidentified), Item
(high-alert, controlled) and Medical Department (discharge template); and seeds bed statuses, discharge clearances, a
standard discharge summary template and the starter nursing forms. Then set up nursing stations (beds, ward and IP
pharmacy warehouses), room charge policies, advance rules and approver rules. Communication stays in dry-run until
you switch it off in HMIS IP Settings. Existing beds start as Vacant Clean.

### Doctor share (v1.4)

`hmis.patches.v1_4.doctor_share` adds the *HMIS Share Approver* and *HMIS Medical Director* roles; the procedure team on Clinical Procedure; the authorising doctor on Lab Test; and the performing, ordering and authorising doctors on Sales Invoice Item. It seeds the Global, Kenya and India policy packs and the rejection reason codes, and converts old fee-share rules and entries. After migrating, add a Facility policy and doctor contracts, and check the converted rules: their trigger is kept on each rule.

`hmis.patches.v1_4.share_tax_rules` (v1.4.1) seeds the Kenya WHT and India TDS 194J tax rule masters and links them to the country packs. It renames the policy options "Doctor-approved only" to "Marked at billing" and "Recover" to "Recover automatically", and adds the *Discount Adjusts Doctor Share* tick to Sales Invoice. Review the seeded tax rules with your tax adviser and set each rule's liability account.

## 5. Uninstall

`bench --site <site> uninstall-app hmis` removes all `hmis_` custom fields.
Core healthcare data is untouched.
