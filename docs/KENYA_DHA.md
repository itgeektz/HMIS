# Kenya Digital Health Agency (DHA) module

The `Kenya DHA` module links HMIS to the Kenyan HIE:

- Client Registry
- Health Worker and Facility registries
- SHA eligibility and benefits
- SHA eClaims, including SHIF, PMF and ECCIF
- Shared Health Record (SHR)
- Referrals
- KNHTS terminology

It is designed around **DHA rules** and **hospital revenue protection**. It does not copy any existing vendor screen.

Every behaviour sits behind a switch in **DHA Settings**. With *Enabled* off, the module does nothing. With it on, each feature can still be switched off on its own; a switched-off feature drops out of the visit journey, and its API calls refuse with a clear message.

## 1. Switches (DHA Settings → Features)

| Switch | What it controls |
|---|---|
| Client Registry | ID lookup at registration. Offline: register as unverified and create a reconciliation ToDo. |
| Eligibility | SHA cover check and scheme (UHC / PMF). Offline: marked *Pending*, and the patient is still seen. |
| Claim consent | Claim OTP at visit start and the visit-end discharge OTP. |
| Preauth | Normal and elective (pre-visit) preauthorisation, with SHA's reasons shown. |
| eClaims | Claim open, lines, preview and submit/discharge, plus intervention switch/add. |
| ECCIF emergency | Emergency claim with no CR, eligibility or OTP; 24-hour deadline from presentation. |
| ICU switch | Ward ⇄ ICU/HDU/NICU per-diem switch from bed moves (via Ward Mappings); ICU day thresholds. |
| SHR | SHR consent + OTP, FHIR bundle on sign-off (24 h, or 7 days offline), close at checkout. |
| Referrals | Pulls incoming ServiceRequests into *DHA Referral*. |
| Practitioner check | Health Worker Registry licence check. The council follows the cadre (KMPDC / COC / NCK / PPB). |
| Terminology enforcement | Unmapped lines block the claim. No "Others" bucket: a no-code reason is required instead. |
| Preferred drugs | Disease-linked lists approved by the P&T committee, offered in the encounter. |
| Multi-payer | Unlimited payers per visit: SHA first at tariff, then insurers/corporates, cash last. |
| Credit limits | Per-payer limits with alerts; increases go through maker-checker requests. |
| Bed eligibility | Room type allowed by the payer. An upgrade needs a signed Room Upgrade Consent. |
| Claim scrubber | Pre-submission rule check (see §3). |
| Fraud signals | Risk score 0–100 with explained signals; claims at or above the review level wait for a reviewer. |
| Maker-checker | A preparer cannot review their own claim; overrides, mappings, drug lists and credit increases need a second person. |
| Offline queue | Durable outbox for calls that must not be lost, with deadline-ordered retries and a circuit breaker. |

**Environment** can be *Mock*, *UAT* or *Production*:

- **Mock** runs a stateful simulation of the HIE. It needs no credentials and enforces the same rules. Test data:
  - OTP `123456` is the only valid OTP.
  - National ID `00000000` is not in the Client Registry.
  - National ID `99999999` is a deceased patient.
  - National ID `11111111` has no active cover.
  - Practitioner numbers starting with `EXP*` are inactive licences.
- **UAT** and **Production** need a client ID, a client secret and the facility code.

## 2. Visit journey (Patient Visit form)

Two lanes run side by side. Each has its own consent and token, because DHA does not say one OTP covers both. A *Next* banner names the next step, who owns it and its deadline.

```
SHA claim lane                               Shared Health Record lane
Client Registry  ── Reception                SHR consent + OTP ── Reception
SHA eligibility  ── Reception                Clinical care coded ── Doctor / nurse
Claim consent & visit (OTP) ── Reception     Record sent to SHR (automatic, 24 h)
  or ECCIF emergency claim  ── ED            Close SHR visit (OTP) ── Cashier
Preauthorisation ── Claims officer
Critical care (ICU day count) ── Ward
Lines, scrub & preview ── Billing
Fraud / quality review ── Reviewer
Visit-end OTP & submit ── Cashier
```

DHA rules applied along the way:

- **Elective procedures** go through `/claims/authorize`. The patient gives an OTP before the visit, the approval is valid for 7 days, and it cannot be started inside an open admission.
- **No preauth update call exists.** *Correct & resend* cancels the queried preauth and opens a linked, corrected draft.
- **Switch vs add.**
  - Only one per diem can be active at a time.
  - Add-ons (dialysis, surgery) are allowed only for the pairs listed in *Allowed combinations*.
  - Some codes can never be added during an admission (*Blocked in admission*).
  - No per diem can be billed inside a delivery or surgery global period.
- **ICU days.** A warning shows at day 10, preauth is needed from day 13, the maximum is 30 days, and POMSF switches at day 12. All thresholds can be configured.
- **Discharge.**
  - A partial discharge releases the patient while documents are pending; the full discharge must follow within 7 days.
  - A deceased patient needs a DEATH_NOTICE attachment.
  - The registry's deceased flag blocks any new claim.
- **Resubmission.** You may only add documents or diagnoses, or lower amounts.

## 3. Revenue protection

**Claim scrubber.** It runs on preview and in the claim form, and every finding carries an amount at risk. Rules that **block** submission:

- no lines; no diagnosis; no claim doctor; inactive doctor licence
- expired consent; deceased without a reason; unknown patient without a reason
- duplicate claim; missing required document
- line not rendered; result pending; preauth not final
- above tariff; unmapped code; unbundled package item
- line before or after the visit; duplicate line
- submission deadline passed

Rules that **warn**: SHR not confirmed; deadline near.

A blocking rule can be lifted for one claim only through an approved **DHA Override**. The requester cannot approve it, and a decision cannot be changed.

**Fraud signals.** Each signal is explained in plain words:

- claim value far above the clinician's peers
- frequent visits by the same patient
- services billed after death
- lines without clinical evidence
- unbundling
- ICU days billed beyond bed days
- emergency without triage
- attempts to bill above tariff
- duplicate suspicion

The *Fraud review level* setting can be Low (review every claim), Medium or High.

**Lab and orders.**

- A lab test whose sample has been collected cannot be cancelled without a CANCEL_AFTER_SAMPLE override.
- Lines that were never processed, or were cancelled, leave the claim automatically.

**Terminology.**

- Mappings follow maker-checker, and an edited approved mapping returns to Draft.
- The SHA code is chosen by setting (OP/IP), by scheme, and optionally by a rule such as `distance_km<=25:SHA-01-001;>25:SHA-01-002` for ambulance distance.
- An LOINC code must match the result's unit.

**Payers.**

- SHA is billed first, at tariff, and the copay carries to the next payer.
- Credit-limit alerts are raised.
- A payer that requires it must have the insurer portal visit ID at registration.
- One draft invoice is created per payer.

## 4. Fallbacks (DHA down)

| Situation | Behaviour |
|---|---|
| CR / eligibility unreachable | Patient registered and seen; a reconciliation task is created; eligibility shows *Pending*. |
| Health Worker Registry unreachable | The last verified result (within 24 h) is used and labelled as cached. |
| Emergency claim, SHA unreachable | Care continues; the claim is queued with its 24-hour deadline and created automatically when DHA returns. |
| Claim submit unreachable | Queued with an idempotency key, so it is never sent twice; retried in deadline order. |
| SHR unreachable | Clinical sign-off is never blocked; the bundle is queued and the deadline moves to the 7-day offline rule. |
| Repeated failures | The circuit breaker opens, and calls are queued instead of making staff wait. The Control Centre shows *DHA unavailable — queuing*. |

Items that keep failing go *Dead* after the maximum number of attempts, and billing and records staff are alerted. Every call is logged in **DHA Transaction Log**, with OTPs, tokens and secrets redacted.

## 5. Screens

- **Patient Visit**:
  - Journey lanes with one-click actions and OTP prompts.
  - Payer split preview with a per-line split bar.
  - Draft invoices for each payer.
  - Credit increase request.
- **SHA Preauth**:
  - SHA decision panel showing SHA's own words from notes, item, diagnosis and doctor responses, flags and the finalize note.
  - Document checklist.
  - Submit (with OTP for elective procedures), Refresh, and Correct & resend.
- **SHA Claim**:
  - Revenue-protection panel: blocking findings, amount at risk, risk score with its signals, review status.
  - Pull lines, Run scrubber, Change intervention, Request override, Approve/Reject (reviewer), Scrub & preview, Visit-end OTP & submit.
  - Deadline banner.
- **DHA Control Centre** (`/app/dha-control-centre`):
  - Connection state and feature switches.
  - KPIs: value at risk, claims due within 24 h, review queue, SHR compliance, queued calls, unmapped lines, preauths needing correction, new referrals.
  - Worklists for each KPI.
  - *Process queue now* and *Reset circuit*.
- **Terminology Workbench** (`/app/terminology-workbench`):
  - Unmapped worklist for each code system, with guidance for that system.
  - Quick-map dialog that saves the mapping as a Draft for a second person to approve.
- **Patient Encounter → Preferred drugs**: approved lists for the coded diagnoses; *Add* fills the prescription and re-runs the order checks.
- **Healthcare Practitioner → Verify licence**.

## 6. Setup checklist

1. Fill in DHA Settings: start in Mock, set the facility code and level, and switch on the features you need.
2. Load or sync the SHA interventions. A starter set is seeded; set real tariffs, levels and required documents.
3. Map the Healthcare Service Unit Types to SHA per-diem codes in *Ward Mappings*.
4. On each Healthcare Practitioner, set the cadre and registration number, then run *Verify licence*.
5. Map items, lab templates and procedures in the Terminology Workbench, and have them approved.
6. Have the P&T committee approve the preferred drug lists.
7. Set up the payer plans: payer kind, insurer visit ID requirement, credit limits, allowed room types.
8. Assign the roles: *HMIS Claims Reviewer* for reviewers; Billing and Front Desk as usual.
9. Switch the environment to UAT with credentials, run the end-to-end checks, then switch to Production.
