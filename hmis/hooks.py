from . import __version__ as app_version  # noqa: F401
from .constants import PROTECTED_DOCTYPES as _PROTECTED

app_name = "hmis"
app_title = "HMIS"
app_publisher = "itgeektz"
app_description = "Global Hospital Management Information System on Frappe/ERPNext Healthcare (v14-v17)"
app_email = "info@itgeektz.com"
app_license = "MIT"
app_icon = "octicon octicon-pulse"
app_color = "#0E7C86"

# honoured by v15+, ignored by v14
required_apps = ["frappe", "erpnext", "healthcare"]

add_to_apps_screen = [
	{"name": "hmis", "logo": "/assets/hmis/images/hmis.svg", "title": "HMIS", "route": "/app/patient-visit"}
]

after_install = "hmis.setup.install.after_install"
after_migrate = "hmis.setup.install.after_migrate"
before_uninstall = "hmis.setup.install.before_uninstall"

# --------------------------------------------------------------------------- client scripts
doctype_js = {
	"Patient Encounter": "public/js/patient_encounter.js",
	"Vital Signs": "public/js/vital_signs.js",
	"Patient": "public/js/patient.js",
	"Patient Appointment": "public/js/patient_appointment.js",
	"Sales Invoice": "public/js/sales_invoice.js",
}

# --------------------------------------------------------------------------- document events
# Record access is enforced for the doctypes in hmis.constants.PROTECTED_DOCTYPES
# when they are also enabled in HMIS Settings > Protected DocTypes.

doc_events = {
	"Patient Appointment": {
		"after_insert": "hmis.events.patient_appointment.after_insert",
		"on_update": "hmis.events.patient_appointment.on_update",
		"on_cancel": "hmis.events.patient_appointment.on_cancel",
	},
	"Vital Signs": {
		"validate": "hmis.events.vital_signs.validate",
		"on_submit": "hmis.events.vital_signs.on_submit",
		"on_cancel": "hmis.events.vital_signs.on_cancel",
	},
	"Patient Encounter": {
		"validate": "hmis.events.patient_encounter.validate",
		"before_submit": "hmis.events.patient_encounter.before_submit",
		"on_submit": "hmis.events.patient_encounter.on_submit",
		"on_cancel": "hmis.events.patient_encounter.on_cancel",
	},
	"Patient": {
		"validate": "hmis.events.patient.validate",
	},
	"Sales Invoice": {
		"validate": "hmis.events.sales_invoice.validate",
		"before_submit": "hmis.events.sales_invoice.before_submit",
	},
	"Healthcare Practitioner": {"on_update": "hmis.events.practitioner.on_update"},
	"Specialty Sharing Group": {"on_update": "hmis.utils.context.clear_policy_cache"},
	"HMIS Settings": {"on_update": ["hmis.utils.context.clear_policy_cache", "hmis.events.practitioner.narrow_all_hook"]},
	"HMIS Clinical Staff": {"on_update": "hmis.utils.context.clear_user_cache"},
	"HMIS Company Settings": {"on_update": "hmis.utils.context.clear_policy_cache"},
}

for _dt in _PROTECTED:
	doc_events.setdefault(_dt, {})["onload"] = "hmis.events.audit.on_load"

# --------------------------------------------------------------------------- permissions
has_permission = {dt: "hmis.permissions.has_permission" for dt in _PROTECTED}
permission_query_conditions = {
	dt: "hmis.permissions.query_conditions_" + dt.lower().replace(" ", "_") for dt in _PROTECTED
}

override_whitelisted_methods = {
	"healthcare.healthcare.doctype.patient_appointment.patient_appointment.update_status": "hmis.events.patient_appointment.update_status",
}

# --------------------------------------------------------------------------- scheduler
scheduler_events = {
	"cron": {
		"*/10 * * * *": [
			"hmis.api.token.expire_stale_tokens",
			"hmis.api.token.mark_no_shows",
		],
	},
	"hourly": ["hmis.api.emr.expire_grants"],
}

# --------------------------------------------------------------------------- website
website_route_rules = [{"from_route": "/hmis-checkin", "to_route": "hmis_checkin"}]

jinja = {"methods": ["hmis.api.token.qr_checkin_url"]}

# Tests run with: bench --site <site> run-tests --app hmis
before_tests = "hmis.tests.fixtures.before_tests"
