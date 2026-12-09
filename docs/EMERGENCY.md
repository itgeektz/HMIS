# Emergency department (ER)

Module **HMIS Emergency**. Rules are in `hmis/engine/er.py` (unit-tested without Frappe); actions in `hmis/er/case.py`; the board is the page **ER Board** (`/app/er-board`).

## Flow

1. **Arrival.** Front desk, nurse or doctor saves an **HMIS Emergency Registration** (known patient, or unknown with sex and approximate age; the patient gets a temporary name). Saving creates the Patient Visit (type Emergency) and opens an **HMIS ER Case** (`ERC-YYMMDD-####`). A level picked at the door (e.g. Red) counts as the first triage. `open_case` does the same for a known patient and refuses a second open case.
2. **Triage** (nurse or doctor). The scale is set in **HMIS ER Settings**:
   - **SATS** (default): enter mobility, RR, HR, systolic BP, temperature, AVPU and trauma; TEWS is computed (≥7 Red, 5–6 Orange, 3–4 Yellow, 0–2 Green). An emergency or very-urgent sign upgrades the level, never downgrades it. Choosing a different level needs a reason. Paediatric patients: choose the level with a reason (the adult TEWS bands do not apply).
   - **ESI** or **Manchester**: the nurse chooses the level.
   - Every triage and re-triage is kept in the case's triage log with time, user, TEWS and reason.
3. **Board.** Untriaged patients first, then by urgency and arrival. Each card shows waiting time and missed targets: not triaged within 10 min (setting), not seen within the level's target (Red immediately, Orange 10 min, Yellow 60 min, Green 4 h), observation longer than the limit. Bays are the child units of the service unit group set as *Bay group*; a bay holds one open case. The board refreshes every 30 s.
4. **Treatment** (doctor). *See patient* records the time seen, opens a Patient Encounter for notes and orders (lab, radiology and drugs use the normal encounter flow) and adds the ER attendance fee if one is set. Further charges can be added to the case (*treat first*: nothing is collected before treatment).
5. **Observation.** Start and end on the board. When it ends (or at disposition) the observation item is charged once per block started (default 6 h). Stays beyond the maximum (default 24 h) are flagged.
6. **Disposition.**

   | Disposition | Who | Needs | Charges go to |
   |---|---|---|---|
   | Discharged | doctor | patient seen | draft Sales Invoice |
   | Admitted | doctor | patient seen | an Emergency admission (`request_admission`); every ER charge is posted to it without the money gate |
   | Referred | doctor | patient seen, facility named | draft Sales Invoice |
   | LAMA | nurse or doctor | signed discharge-against-advice form | draft Sales Invoice |
   | Absconded | nurse or doctor | – | draft Sales Invoice |
   | Died | doctor | time and cause of death | draft Sales Invoice |

   Each charge row records where it went. Turn off *Invoice on disposition* to bill another way.

## Medico-legal and mass casualty

- Tick **Medico-legal** (with the police OB number) on the registration; it carries to the case and shows as *MLC* on the board.
- **Mass Casualty** on the board registers 1–500 unidentified casualties in one step. Each gets a temporary ID `MCI-YYMMDD-001 …` (or your batch name) in *Identifying marks*, a patient, a visit and an ER case tagged with the batch. Identify them later from the registration (`identify_patient`).

## Reports

*Today's KPIs* on the board (`hmis.er.case.kpis`): cases, median door-to-triage, door-to-doctor and length of stay, left without being seen (LAMA or absconded before a doctor), counts by level and by disposition. Pass `from_date` / `to_date` for other periods.

## Set-up

1. HMIS ER Settings: scale, door-to-triage minutes, bay group, observation maximum, block hours and item, ER fee item.
2. Create the ER bays as non-group service units under one group unit.
3. Give staff the roles HMIS Front Desk (arrival, mass casualty), HMIS Nurse (triage, bays, observation, LAMA/absconded) and Physician (treatment and all dispositions).
