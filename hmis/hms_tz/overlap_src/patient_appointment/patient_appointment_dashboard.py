# Adapted from hms_tz (Aakvatech, MIT licence; see NOTICE.md).
from __future__ import unicode_literals
from frappe import _


def get_data():
    return {
        "fieldname": "appointment",
        "non_standard_fieldnames": {"Patient Medical Record": "reference_name"},
        "transactions": [
            {
                "label": _("Consultations"),
                "items": ["Patient Encounter", "Vital Signs", "Patient Medical Record"],
            }
        ],
    }
