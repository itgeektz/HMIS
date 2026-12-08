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

## Still to merge: logic inside hms_tz's copies of Healthcare doctypes

hms_tz carried full copies of 22 Healthcare doctypes. HMIS keeps one definition (Healthcare's).
The functions the NHIF code calls are served from the saved hms_tz code in
`hmis/hms_tz/overlap_src/` through `hmis/tz/overrides.py`. The behaviour hms_tz changed inside
their controllers is being reviewed method by method and moved into the pack as gated handlers:

| Doctype | hms_tz-only functions | Changed methods |
|---|---|---|
| Patient Appointment | cancel_open_appointment, check_payment_fields_reqd, make_insurance_claim, event helpers | validate_overlaps, invoice_appointment, update_status, get_available_slots, availability, reminders |
| Patient Encounter | create_healthcare_service_order, make_insurance_claim, get_quantity, medical-record sync | validate, on_submit, on_cancel, create_therapy_plan, create_patient_referral |
| Inpatient Record | validate_invoiced_inpatient, add_bed_charge, validate_discharge | admit / transfer / discharge, scheduling, leave |
| Lab Test | make_insurance_claim, medical-record sync | sample creation, results, creation from encounter / invoice |
| Patient | billing info, contacts, phone | customer creation, registration invoice, naming |
| Medication, Lab Test Template, Clinical Procedure Template, Therapy Type, Healthcare Service Unit (Type) | item price helpers | item / item-price sync |
| Healthcare Practitioner, Therapy Session | medical-record sync | validation, invoicing |

Until a row is merged, a Tanzanian site gets Healthcare's behaviour for that method plus the hms_tz
hook-based behaviour (NHIF API handlers), which was already outside those controllers.
