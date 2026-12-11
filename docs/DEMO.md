# Demo data

For a test site only (e.g. `hmis.local`). Finish the setup wizard first and keep `bench start` running in another terminal.

```bash
bench --site hmis.local execute hmis.demo.load      # set-up and today's activity; safe to run again
bench --site hmis.local execute hmis.demo.today     # another day: add that day's activity
bench --site hmis.local execute hmis.demo.summary   # counts
```

Set-up (matched by name and updated on every run, never duplicated):

- 9 departments; 7 doctors with consultation items and fees; nurses, lab, front desk, billing and a medical superintendent. Users are `first.last@demo.hmis`, password `Demo@2026`.
- Services (ER fee, observation, bed days, X-ray, dressing ...) and 11 drugs and consumables with selling prices; opening stock in *Main Pharmacy*.
- 3 OPD rooms; General Ward A (6 beds), Maternity (4), ICU (2) with nursing stations, room charges and an IP advance rule; ER with 4 bays and a resuscitation bay.
- 11 lab tests with specimen and container (one outsourced), OP and ward collection points, a reference lab; HMIS lab workflow on.
- OPD: service point *OPD Reception* (tokens OP-), appointment types, Mon–Sat schedules for every doctor, Cash / M-Pesa / Card, fee at registration, 7-day free follow-up, pharmacy stores.
- Money: M-Pesa (STK and B2C) and WhatsApp in dry run; approver rules for every request type with WhatsApp polls (Approve / Reject / Approve 50% / Need info), small refunds auto-approved, escalation to the medical superintendent.
- 20 patients.

Today's activity (once a day; `force=1` adds more): OPD Desk with a patient at each step (awaiting vitals, ready for the doctor, with the doctor, fee to collect, a booked and a checked-in appointment, one tomorrow) and Fatuma Said walked through the whole journey (fee, vitals, malaria consultation, bill paid by M-Pesa, lab results released, drugs dispensed, visit closed); lab orders for 3 patients with one set of samples collected, 6 ER cases (Red in a bay under treatment, Orange from TEWS, a child waiting past the triage target, an unknown medico-legal casualty, one in observation, one discharged to a draft invoice) 3 admitted patients; Catherine Moraa admitted, deposit by M-Pesa, charged, discharged with the final bill paid from the deposit and the rest refunded by cheque after a WhatsApp approval; Fatuma Said returning 6 tablets for a cash refund.

Messages (SMS, e-mail) are set to dry-run on the demo site.
