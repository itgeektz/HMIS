# Tanzania pack (from hms_tz and NHIF) and the regency workflow

## Switching on

*HMIS Settings > Country Packs*:

* **Enable Tanzania Pack (hms_tz / NHIF)**: installs the hms_tz custom fields and property setters
  (`hmis.tz.setup.enable`, idempotent, re-run on every migrate while on) and runs every hms_tz
  document and scheduler handler. Handlers run only for documents whose company is in Tanzania
  (documents without a company, such as Patient, follow the switch alone). Client scripts check
  `frappe.boot.hmis_tanzania`.
* **Create Sales Orders from Encounters (regency workflow)**: on encounter submit, creates Sales
  Orders for drugs, labs and procedures, and checks stock on Sales Orders and Invoices. The warehouse
  comes from HMIS Company Settings (OPD cash, OPD insurance or IPD warehouse) instead of the company
  names regency had hard-coded.

Custom fields are per site. With the Tanzania pack on, hms_tz's mandatory fields and Patient rules
apply to every company on the site, as they did under hms_tz, so use the pack on sites that serve
Tanzanian hospitals.

## What was merged

* 96 hms_tz / NHIF doctypes, 21 reports, 13 print formats, pages, dashboards and the NHIF API code,
  with import paths moved into HMIS; `csf_tz` is no longer needed (its debug `console` is replaced);
  `vfd_tz` stays optional exactly as in hms_tz.
* 179 fields that hms_tz had added to its own copies of 20 Healthcare doctypes, created as custom
  fields with the same names when the pack is switched on (`hmis/tz/overlap_fields.json`).
* hms_tz field and property-setter patches (48), run by the switch; links to doctypes of apps that
  are not installed (for example csf_tz's *Common Occupation*, education's *Fees*) are skipped.
* Healthcare v15 renames applied: *Medical Code* is *Code Value*, *Medical Code Standard* is
  *Code System*. Drug Prescription *quantity* stays an integer (Healthcare's definition).

## What hms_tz changed inside its copies of Healthcare doctypes

hms_tz carried full copies of 22 Healthcare doctypes for two reasons: hospital rules, and fields and
logic aligned with the NHIF API. HMIS keeps one definition (Healthcare's) and sorts hms_tz's changes:

**Global hospital rules → HMIS core, HMIS Settings > Hospital Rules** (off by default; switched on
for a site moving from hms_tz)

| Rule | From hms_tz |
|---|---|
| Nightly cancel of yesterday's open appointments with no submitted encounter and no invoice | `cancel_open_appointment` |
| Appointment cannot be cancelled with a submitted encounter or an invoice; draft encounters removed | `update_status` |
| Cash inpatients cannot be discharged with unbilled beds, consultations or appointments (Company flag can allow) | `validate_invoiced_inpatient` |
| Discharge with open returns / procedures blocked, draft lab, radiology and delivery notes warned; no discharge before admission | `validate_discharge` |
| Lab test, procedure, therapy, service unit type and medication masters are disabled, not deleted; billable ones need a rate | template `on_trash` / `validate` |

**NHIF alignment → Tanzania pack**

| Rule | From hms_tz |
|---|---|
| 179 fields hms_tz added to its copies (coverage plan, limits, approval numbers, NHIF item references ...) | doctype JSON |
| Therapy plans skip therapies cancelled, over the coverage limit or not available in-house, and carry appointment, age, sex and coverage plan | `create_therapy_plan` |
| NHIF claims, authorisation, card verification, item and price sync, service orders | NHIF API handlers (already outside those doctypes) |

**Lab rules → the HMIS lab module** (being built): invoiced flag carried from prescription to lab test
and sample, sample collection per invoice, secondary-unit results with a mandatory conversion factor.

**Not carried over**: code that was older Healthcare code rather than an hms_tz change (practitioner
naming, item creation details, appointment invoicing that Healthcare v15 does itself), and
`make_insurance_claim`, which hms_tz had disabled.

The helpers the NHIF code called from hms_tz's copies now live in the Tanzania pack
(`hmis/tz/appointment.py`: availability by Practitioner Availability, appointment item for insurance
plans, payment-field check; `hmis/tz/patient.py`: customer creation and patient details) or come from
Healthcare (lab tests from an invoice, therapy plans, with the pack's coverage rules applied by hooks).
Appointment status changes go through HMIS (`hmis.events.patient_appointment.update_status`), which
applies the cancellation guard. The saved hms_tz copies in `hmis/hms_tz/overlap_src/` are kept only as
reference and to rebuild `overlap_fields.json`; nothing imports them.
