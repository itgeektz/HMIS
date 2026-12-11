# Outpatient department (OPD)

Screen: **OPD Desk** (`/app/opd-desk`): today's visits by step, with the next action on each row. The same actions are on the Patient Visit form under **OPD**. Code: `hmis/api/opd.py`, `hmis/api/visit.py`, `hmis/api/token.py`.

## The journey

| Step | Who | What happens |
|---|---|---|
| Walk-in | Front desk | *New walk-in*: existing or new patient, doctor, payer. A token (e.g. OP-007) and a visit are created; for cash patients the consultation fee can be paid there (Cash, M-Pesa, Card with reference). |
| Appointment | Front desk | *Book appointment* creates the appointment and a **Booked** visit; *Check in* on the day issues the token and registers. |
| Vitals | Nurse | *Record vitals* opens Vital Signs for the visit; on submit NEWS2 is scored and the visit becomes **Ready for Consultation**. (Turn off *Require vitals before consultation* to skip.) |
| Consultation | Doctor | *Start consultation* opens the encounter: ICD-11 diagnosis, lab, radiology, procedures and drugs with live order checks. Submitting moves the visit to **Orders Pending** (or **Completed** if nothing was ordered) and creates the pharmacy dispense. |
| Bill | Cashier | *Bill visit*: patient invoice (and the insurer's invoice for insured visits) for the orders, plus the consultation fee if it was not collected at registration. *Collect payment* submits and pays it. |
| Lab | Lab | Paid lab lines become lab requests: sample collection, reception, results, verification and release (see LABORATORY.md). |
| Pharmacy | Pharmacist | The dispense from the encounter is checked against stock and submitted. |
| Close | Desk, nurse, doctor | *Close visit* once the encounter is submitted; unpaid or draft bills are reported, not blocked. Visits left in Orders Pending are closed automatically overnight (setting). |

*Cancel* is possible until the doctor starts; a paid consultation fee must be refunded with a credit note first.

## Consultation fee

The fee and its item come from the doctor (Healthcare Practitioner: *OP Consulting Charge Item* and *OP Consulting Charge*). HMIS Settings > Hospital Rules:

- **OPD Consultation Fee**: *At registration* (cash patients pay before the queue) or *On the visit bill*. Insured patients always go on the visit bill, as the payer's share.
- **Free Follow-up Days**: a new visit to the same doctor within these days of a paid consultation is marked *Free Follow-up*.
- **Auto Close OPD Visits**.

The visit shows the fee state: To Collect, Billed, Paid, On Visit Bill, Free Follow-up or Waived (*waive_consultation* needs Billing or Medical Superintendent, with a reason).

## Set-up

1. Doctors: department, consultation item and fee, a Practitioner Schedule.
2. HMIS Service Point for the reception (token prefix, department).
3. HMIS Company Settings: OPD cash / insurance pharmacy warehouses.
4. Modes of payment with an account for the company (Cash, M-Pesa, Card).
5. Staff: a user with the role (HMIS Front Desk, HMIS Nurse, Physician, HMIS Billing) and an HMIS Clinical Staff record for the company. HMIS gives these roles the rights they need on Patient, Appointment, Vital Signs, Sales Invoice and Payment Entry on install and every migrate.

`bench --site <site> execute hmis.demo.load` sets all of this up on a test site.
