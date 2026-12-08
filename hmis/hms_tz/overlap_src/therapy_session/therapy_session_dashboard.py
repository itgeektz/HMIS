# Adapted from hms_tz (Aakvatech, MIT licence; see NOTICE.md).
from __future__ import unicode_literals
from frappe import _


def get_data():
    return {
        "fieldname": "therapy_session",
        "transactions": [{"label": _("Assessments"), "items": ["Patient Assessment"]}],
    }
