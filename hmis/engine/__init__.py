"""Pure-python business engines.

Nothing in this package imports frappe. Every rule that matters clinically or
financially (queue ordering, geofence/QR check-in, record access, vitals
scoring, ICD-11 validation, order safety checks, payer split) lives here so it
can be unit tested without a bench and behaves identically on Frappe v14-v17.
The frappe adapters in ``hmis.api`` / ``hmis.events`` only gather data and call
these functions.
"""
