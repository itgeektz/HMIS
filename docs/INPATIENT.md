# Inpatient (IPD) module

The inpatient module runs a stay from the admission request to the gate pass. The **HMIS Admission** record owns the bed, the care team, every order and every charge for the stay. It is built on Frappe Healthcare's service units, encounters, lab tests and procedures, and on ERPNext stock.

## Flow

```
Admission request ─▶ payer + advance rules ─▶ bed reserved + wristband ─▶ ward receives (scan)
   ─▶ care: forms, notes, orders (money gate), medication chart, indent/returns, transfers
   ─▶ discharge started ─▶ clearances ∥ discharge summary ─▶ bill locked ─▶ refund ─▶ gate pass ─▶ housekeeping
             ▲                                                                         │
             └──────────────────────── discharge reversed (reason; approval after gate pass) ┘
```

## Screens

| Screen | What it does |
|---|---|
| HMIS Admission | Status banner, care team, bed, advance/credit, discharge clearances. Its action groups are **Bed** (reserve, receive, transfer, care team, wristband), **Billing** (advance, interim bill, credit increase, discount), **Care** (forms, notes, prescribe, medication chart, indent, returns, bedside test, refer, reconcile, history) and **Discharge** (start, summary, lock bill, refund, gate pass, reverse). |
| Bed Board (`/app/bed-board`) | Every bed, coloured by status and filtered by station and status; opens the admission or the bed |
| Nursing Station (`/app/nursing-station`) | Patients, doses due or missed, arrivals and transfers in, discharges, orders waiting for money; ward stock use and indents |
| HMIS Emergency Registration | Minimal ER registration. An unidentified patient gets a temporary name (e.g. "Unknown Male ~30y 0007") and is identified later on the same record. Admit from here. |
| HMIS Form Template | Form designer: fields, scores (`Label|score`), score bands with alerts, and the screens the form is offered on (by visit type, age, sex, specialty). Preview button. |
| HMIS Approval Request | Designated approvers approve or reject with the code from the SMS or email; codes can be re-sent |
| HMIS Discharge Summary | Built from a template (sections: text, diagnoses, procedures, current, historic and discharge prescriptions, results, images, vitals, forms, follow-up). Each section can be refreshed from the record. Signed by the configured roles. |
| Print formats | HMIS Wristband (fields, size, QR, red allergy border from settings), HMIS Interim Bill, HMIS Gate Pass |

## Configuration (HMIS IP Settings and masters)

| Setting | Default |
|---|---|
| Bed statuses (HMIS Bed Status master) | Vacant Clean → Reserved → Occupied → Discharge Pending → Vacated Dirty → Housekeeping → Vacant Clean; Blocked. Colours and allowed next statuses are editable. |
| Bed reservation timeout | 120 min |
| Room-charge day | Midnight, with a half day for admission at or after 18:00 (or 24 h blocks) |
| Room charges and automatic charges | HMIS Room Charge Policy per room type: daily room item and rate, plus automatic charges (every day or once per admission), each optionally skipped for a payer kind such as SHA |
| Advance and default credit | HMIS Advance Rule per visit type (OP, IP, day care, ER), optionally per room type and payer kind; the most specific rule wins |
| Money gate | On. Orders (lab, procedure, radiology, patient indents, ward stock) are released only when the advance, credit or payer cover allows. Emergency-tagged patients are released for 24 h after arrival. Billing is warned at 80% used. |
| Approvals | HMIS Approver Rule: designated users per request type (credit limit, discount, refund, split, reversal) and amount band. The requester never approves. SMS, email and OTP can each be switched off. |
| Sandbox | Communication dry run is on: SMS, email and events are written to HMIS Communication Log, never sent |
| Refund approval | Above the configured amount; 0 = every refund |
| Medicines billed on | Dispense (returns reverse the charge) or Administration |
| Note editing | Only the author, until signed or for 24 h; after that addenda only |
| Discharge summary | Draft roles: Primary Consultant, Assistant Doctor, Ward Doctor. Sign roles: Primary Consultant. Both configurable. Templates are per specialty or doctor (Medical Department → Discharge Summary Template). |
| Discharge clearances | HMIS Clearance Type: role, mandatory, sequence, site, visit types, automatic checks (pharmacy returns, pending orders, discharge medicines, SHA documents) |
| Gate pass checklist | Bill locked, payment, fit/AMA, summary signed, discharge medicines, refund, wristband removed (selectable) |
| Reversal window | 6 h after the gate pass, with an approved Reversal request |
| Specialty Sharing Group | Each group chooses whether its doctors see OP, IP, day-care and ER patients, and read-only or read-and-order access. Assigned care-team members always see their patients. |

## Safety rules built in

- **Identity.** A wristband scan is checked at ward arrival and at every dose; a mismatch is refused.
- **High-alert and controlled medicines** (Item flags) need a second nurse to witness the dose, and controlled ward-stock use needs two signatures.
- **Medication reconciliation** at admission, transfer and discharge (HMIS Medication Reconciliation).
- **Verbal orders** must be signed by a doctor within the window.
- **Missed doses.** Doses still due 2 h after their time are marked Missed and shown on the station worklist.
- **Early-warning scores.** A form whose band carries an alert notifies the consultant.
- **Starter forms:** Morse Fall Scale, Braden Scale, MUST, numeric pain score, admission nursing assessment, SBAR handover. All can be edited.
- **Locked bill.** No new charges after the bill is locked (credit notes only), and a signed summary cannot be edited unless the discharge is reversed.

## SHA

A bed transfer to a room type mapped in DHA Settings → Ward Mappings switches the SHA per diem, for example ward to ICU. The insurance-desk clearance can be tied to the SHA documents check. If a discharge is reversed after the SHA claim was sent, a task for the claims desk is created.
