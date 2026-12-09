"""Emergency department: triage, ER board, treatment, observation, disposition, mass casualty.

Arrival uses HMIS Emergency Registration (it creates the patient, also an unidentified one); each
registration opens an HMIS ER Case. Rules live in hmis.engine.er.
"""
