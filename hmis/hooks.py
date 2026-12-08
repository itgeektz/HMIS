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
required_apps = ["frappe", "erpnext", "hrms", "healthcare"]

add_to_apps_screen = [
	{"name": "hmis", "logo": "/assets/hmis/images/hmis.svg", "title": "HMIS", "route": "/app/patient-visit"}
]

after_install = "hmis.setup.install.after_install"
after_migrate = "hmis.setup.install.after_migrate"
before_uninstall = "hmis.setup.install.before_uninstall"

app_include_css = ["/assets/hmis/css/hmis.css"]
app_include_js = ["/assets/hmis/js/hmis_ui.js", "/assets/hmis/js/hmis_ip.js"]

# --------------------------------------------------------------------------- client scripts
doctype_js = {
	"Patient Encounter": "public/js/patient_encounter.js",
	"Vital Signs": "public/js/vital_signs.js",
	"Patient": "public/js/patient.js",
	"Patient Appointment": "public/js/patient_appointment.js",
	"Sales Invoice": "public/js/sales_invoice.js",
	"Employee": "public/js/employee.js",
	"Healthcare Practitioner": "public/js/healthcare_practitioner.js",
}

# --------------------------------------------------------------------------- document events
# Record access is enforced for the doctypes in hmis.constants.PROTECTED_DOCTYPES
# when they are also enabled in HMIS Settings > Protected DocTypes.

doc_events = {
	"Patient Appointment": {
		"validate": "hmis.hr.roster.validate_appointment",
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
		"before_submit": ["hmis.events.patient_encounter.before_submit", "hmis.hr.credentials.validate_encounter_prescriber"],
		"on_submit": ["hmis.events.patient_encounter.on_submit", "hmis.ops.dispense.from_encounter", "hmis.dha.events.encounter_on_submit"],
		"on_cancel": "hmis.events.patient_encounter.on_cancel",
	},
	"Patient": {
		"validate": ["hmis.events.patient.validate", "hmis.dha.events.patient_validate"],
	},
	"Patient Visit": {"validate": "hmis.dha.events.patient_visit_validate"},
	"Inpatient Record": {"on_update": "hmis.dha.events.inpatient_record_on_update"},
	"Lab Test": {
		"before_cancel": "hmis.dha.events.lab_test_before_cancel",
		"before_insert": "hmis.ip.events.order_before_insert",
		"after_insert": "hmis.ip.events.order_after_insert",
		"on_cancel": "hmis.ip.events.order_on_cancel",
		"on_trash": "hmis.ip.events.order_on_cancel",
	},
	"Clinical Procedure": {
		"before_insert": "hmis.ip.events.order_before_insert",
		"after_insert": "hmis.ip.events.order_after_insert",
		"on_cancel": "hmis.ip.events.order_on_cancel",
	},
	"Radiology Examination": {
		"before_insert": "hmis.ip.events.order_before_insert",
		"after_insert": "hmis.ip.events.order_after_insert",
		"on_cancel": "hmis.ip.events.order_on_cancel",
	},
	# ---- inpatient
	"HMIS Admission": {"validate": "hmis.ip.events.admission_validate"},
	"HMIS Emergency Registration": {"before_insert": "hmis.ip.events.emergency_before_insert"},
	"HMIS Transfer Request": {"validate": "hmis.ip.events.transfer_validate"},
	"HMIS Deposit": {"validate": "hmis.ip.events.deposit_validate", "on_submit": "hmis.ip.events.deposit_on_change", "on_cancel": "hmis.ip.events.deposit_on_change"},
	"HMIS IP Charge": {"validate": "hmis.ip.events.charge_validate"},
	"HMIS IP Settings": {"on_update": "hmis.ip.events.settings_on_update"},
	"HMIS Approval Request": {"validate": "hmis.ip.events.approval_validate"},
	"HMIS Form Template": {"validate": "hmis.ip.clinical.template_validate"},
	"HMIS Form Response": {"validate": "hmis.ip.clinical.form_response_validate", "after_insert": "hmis.ip.clinical.form_response_after_insert"},
	"HMIS Clinical Note": {"validate": "hmis.ip.clinical.note_validate"},
	"HMIS Bedside Test": {"after_insert": "hmis.ip.clinical.bedside_after_insert"},
	"HMIS IP Referral": {"validate": "hmis.ip.clinical.referral_validate"},
	"HMIS IP Medication Order": {"validate": "hmis.ip.medication.order_validate", "after_insert": "hmis.ip.medication.order_after_insert"},
	"HMIS IP Indent": {"validate": "hmis.ip.medication.indent_validate", "after_insert": "hmis.ip.medication.indent_after_insert"},
	"HMIS IP Return": {"validate": "hmis.ip.medication.return_validate"},
	"HMIS Ward Consumption": {"validate": "hmis.ip.medication.consumption_validate", "after_insert": "hmis.ip.medication.consumption_after_insert"},
	"HMIS Discharge Summary": {"validate": "hmis.ip.discharge.summary_validate"},
	"Sales Invoice": {
		"validate": "hmis.events.sales_invoice.validate",
		"before_submit": "hmis.events.sales_invoice.before_submit",
		"on_submit": "hmis.share.accrual.accrue_invoice",
		"on_cancel": "hmis.share.accrual.reverse_invoice",
	},
	"Employee": {
		"validate": "hmis.hr.events.validate_employee",
		"on_update": ["hmis.hr.staff.on_update", "hmis.hr.credentials.clear_cache"],
	},
	"Leave Application": {"on_submit": "hmis.hr.roster.on_leave_approved"},
	"HMIS Credential Type": {"on_update": "hmis.hr.credentials.clear_cache"},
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
			"hmis.dha.service.pull_referrals",
		],
		"*/5 * * * *": ["hmis.dha.outbox.process", "hmis.dha.outbox.confirm_shr"],
		"*/15 * * * *": ["hmis.ip.beds.expire_reservations", "hmis.ip.medication.mark_missed"],
		"5 0 * * *": ["hmis.ip.billing.daily_room_charges", "hmis.share.outcomes.bad_debt"],
	},
	"hourly": ["hmis.ip.billing.daily_room_charges", "hmis.api.emr.expire_grants", "hmis.share.accrual.refresh", "hmis.share.outcomes.apply_due", "hmis.dha.outbox.deadline_alerts", "hmis.dha.service.expire_preauths"],
	"daily": ["hmis.hr.credentials.notify_expiring", "hmis.ops.procurement.daily_reorder"],
}

# --------------------------------------------------------------------------- website
website_route_rules = [{"from_route": "/hmis-checkin", "to_route": "hmis_checkin"}]

jinja = {"methods": ["hmis.api.token.qr_checkin_url", "hmis.ip.billing.hmis_ip_bill", "hmis.share.payout.hmis_share_statement"]}

# Tests run with: bench --site <site> run-tests --app hmis
before_tests = "hmis.tests.fixtures.before_tests"
