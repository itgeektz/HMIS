from . import __version__ as app_version  # noqa: F401
from .constants import PROTECTED_DOCTYPES as _PROTECTED

app_name = "hmis"
app_title = "HMIS"
app_publisher = "itgeektz"
app_description = "Global Hospital Management Information System on Frappe and ERPNext (includes Frappe Health, hms_tz and regency)"
app_email = "info@itgeektz.com"
app_license = "GPL-3.0"
app_icon = "octicon octicon-pulse"
app_color = "#0E7C86"

# honoured by v15+, ignored by v14
required_apps = ["frappe", "erpnext", "hrms"]

add_to_apps_screen = [
	{"name": "hmis", "logo": "/assets/hmis/images/hmis.svg", "title": "HMIS", "route": "/app/patient-visit"}
]

after_install = "hmis.setup.install.after_install"
after_migrate = "hmis.setup.install.after_migrate"
before_uninstall = "hmis.setup.install.before_uninstall"
before_migrate = "hmis.setup.absorb.before_migrate"
before_install = "hmis.setup.absorb.before_install"

app_include_css = ["/assets/hmis/css/hmis.css"]
app_include_js = ["healthcare.bundle.js", "/assets/hmis/js/hmis_ui.js", "/assets/hmis/js/hmis_ip.js", "/assets/hmis/js/hmis_opd.js", "/assets/hmis/js/hmis_finance.js"]

# --------------------------------------------------------------------------- client scripts
doctype_js = {
	"Patient Encounter": "public/js/patient_encounter.js",
	"Vital Signs": "public/js/vital_signs.js",
	"Patient": "public/js/patient.js",
	"Patient Appointment": "public/js/patient_appointment.js",
	"Sales Invoice": ["public/js/healthcare/sales_invoice.js", "public/js/sales_invoice.js", "public/js/hmis_lab_bill.js"],
	"Lab Test": "public/js/hmis_lab_test.js",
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
	"Patient Visit": {"validate": "hmis.dha.events.patient_visit_validate", "on_update": "hmis.api.opd.visit_on_update"},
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
	"HMIS Emergency Registration": {"before_insert": "hmis.ip.events.emergency_before_insert", "after_insert": "hmis.er.case.from_registration"},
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
	"HMIS Settings": {"on_update": ["hmis.utils.context.clear_policy_cache", "hmis.events.practitioner.narrow_all_hook", "hmis.tz.setup.on_settings_update"]},
	"HMIS Clinical Staff": {"on_update": "hmis.utils.context.clear_user_cache"},
	"HMIS Company Settings": {"on_update": "hmis.utils.context.clear_policy_cache"},
}

# ---- from Frappe Health (absorbed into hmis.healthcare)
_HC = "hmis.healthcare."
for _ev, _m in (("on_submit", "create_medical_record"), ("on_cancel", "delete_medical_record"), ("on_update_after_submit", "update_medical_record")):
	doc_events.setdefault("*", {})[_ev] = _HC + "doctype.patient_history_settings.patient_history_settings." + _m


def _add(dt, ev, method):
	cur = doc_events.setdefault(dt, {}).get(ev)
	cur = [] if cur is None else ([cur] if isinstance(cur, str) else list(cur))
	doc_events[dt][ev] = [method] + cur  # Frappe Health's handler first, then HMIS


_add("Sales Invoice", "on_submit", _HC + "utils.manage_invoice_submit_cancel")
_add("Sales Invoice", "on_cancel", _HC + "utils.manage_invoice_submit_cancel")
_add("Sales Invoice", "validate", _HC + "utils.manage_invoice_validate")
_add("Company", "after_insert", _HC + "utils.create_healthcare_service_unit_tree_root")
_add("Company", "on_trash", _HC + "utils.company_on_trash")
_add("Patient", "after_insert", _HC + "regional.india.abdm.utils.set_consent_attachment_details")

override_doctype_class = {"Sales Invoice": _HC + "custom_doctype.sales_invoice.HealthcareSalesInvoice"}
auto_cancel_exempted_doctypes = ["Inpatient Medication Entry"]
global_search_doctypes = {
	"Healthcare": [
		{"doctype": dt, "index": i + 1}
		for i, dt in enumerate([
			"Patient", "Medical Department", "Vital Signs", "Healthcare Practitioner", "Patient Appointment", "Healthcare Service Unit",
			"Patient Encounter", "Antibiotic", "Diagnosis", "Lab Test", "Clinical Procedure", "Inpatient Record", "Sample Collection",
			"Patient Medical Record", "Appointment Type", "Fee Validity", "Practitioner Schedule", "Dosage Form", "Lab Test Sample",
			"Prescription Duration", "Prescription Dosage", "Sensitivity", "Complaint", "Medical Code",
		])
	]
}
domains = {"Healthcare": "hmis.healthcare.setup"}
standard_portal_menu_items = [
	{"title": "Personal Details", "route": "/personal-details", "reference_doctype": "Patient", "role": "Patient"},
	{"title": "Lab Test", "route": "/lab-test", "reference_doctype": "Lab Test", "role": "Patient"},
	{"title": "Prescription", "route": "/prescription", "reference_doctype": "Patient Encounter", "role": "Patient"},
	{"title": "Patient Appointment", "route": "/patient-appointments", "reference_doctype": "Patient Appointment", "role": "Patient"},
]
has_website_permission = {
	"Lab Test": _HC + "web_form.lab_test.lab_test.has_website_permission",
	"Patient Encounter": _HC + "web_form.prescription.prescription.has_website_permission",
	"Patient Appointment": _HC + "web_form.patient_appointments.patient_appointments.has_website_permission",
	"Patient": _HC + "web_form.personal_details.personal_details.has_website_permission",
}
standard_queries = {"Healthcare Practitioner": _HC + "doctype.healthcare_practitioner.healthcare_practitioner.get_practitioner_list"}
treeviews = ["Healthcare Service Unit"]
company_data_to_be_ignored = ["Healthcare Service Unit"]

# ---- laboratory (HMIS Lab Settings > enabled; spec rev 3)
_add("Sales Invoice", "on_submit", "hmis.lab.requests.invoice_submitted")
_add("Sales Invoice", "on_cancel", "hmis.lab.requests.cancel_invoice")
_add("HMIS IP Charge", "after_insert", "hmis.lab.requests.from_ip_charge")
_add("HMIS IP Charge", "on_update", "hmis.lab.requests.ip_charge_update")
for _ev in ("validate", "before_update_after_submit"):
	_add("Lab Test", _ev, "hmis.lab.tests.on_validate")
for _ev in ("on_update", "on_update_after_submit"):
	_add("Lab Test", _ev, "hmis.lab.tests.after_save")
_add("HMIS Lab Settings", "validate", "hmis.lab.common.validate_settings")

# ---- hospital rules from hms_tz (global, switches in HMIS Settings > Hospital Rules)
_add("Inpatient Record", "validate", "hmis.rules.hospital.inpatient_record_validate")
for _dt in ("Lab Test Template", "Healthcare Service Unit Type", "Clinical Procedure Template", "Therapy Type", "Medication"):
	doc_events.setdefault(_dt, {})
	_add(_dt, "on_trash", "hmis.rules.hospital.no_delete_disable_instead")
	_add(_dt, "validate", "hmis.rules.hospital.billable_rate_required")

# ---- Tanzania pack (from hms_tz / NHIF): handlers run only when the pack is on, see hmis.tz.gate
from hmis.tz import pack as _tz  # noqa: E402
from hmis.tz.gate import name_for as _tz_name  # noqa: E402

for _dt, _evs in list(_tz.DOC_EVENTS.items()) + list(_tz.REGENCY_DOC_EVENTS.items()) + list(_tz.TZ_EXTRA_DOC_EVENTS.items()):
	for _ev, _paths in _evs.items():
		for _p in [_paths] if isinstance(_paths, str) else _paths:
			_cur = doc_events.setdefault(_dt, {}).get(_ev)
			_cur = [] if _cur is None else ([_cur] if isinstance(_cur, str) else list(_cur))
			doc_events[_dt][_ev] = _cur + ["hmis.tz.gate." + _tz_name(_p)]
for _dt, _js in _tz.DOCTYPE_JS.items():
	_cur = doctype_js.get(_dt)
	_cur = [] if _cur is None else ([_cur] if isinstance(_cur, str) else list(_cur))
	doctype_js[_dt] = _cur + [_js]
doctype_list_js = dict(_tz.DOCTYPE_LIST_JS)
boot_session = "hmis.tz.gate.boot_session"

for _dt in _PROTECTED:
	doc_events.setdefault(_dt, {})["onload"] = "hmis.events.audit.on_load"

# --------------------------------------------------------------------------- permissions
has_permission = {dt: "hmis.permissions.has_permission" for dt in _PROTECTED}
permission_query_conditions = {
	dt: "hmis.permissions.query_conditions_" + dt.lower().replace(" ", "_") for dt in _PROTECTED
}

override_whitelisted_methods = {
	"hmis.healthcare.doctype.patient_appointment.patient_appointment.update_status": "hmis.events.patient_appointment.update_status",
	# old paths still called by cached browser code after the cut-over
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
	"daily": ["hmis.hr.credentials.notify_expiring", "hmis.ops.procurement.daily_reorder",
		"hmis.healthcare.doctype.patient_appointment.patient_appointment.update_appointment_status",
		"hmis.healthcare.doctype.fee_validity.fee_validity.update_validity_status"],
	"all": ["hmis.healthcare.doctype.patient_appointment.patient_appointment.send_appointment_reminder"],
}

scheduler_events["daily"].append("hmis.rules.hospital.cancel_stale_appointments")
scheduler_events["daily"].append("hmis.api.opd.auto_close_visits")
scheduler_events.setdefault("cron", {}).setdefault("*/5 * * * *", []).append("hmis.finance.approvals.process_timeouts")
_add("Payment Entry", "validate", "hmis.finance.common.payment_entry_validate")
_add("HMIS Dispense", "on_submit", "hmis.finance.opd_drugs.dispense_on_submit")
scheduler_events.setdefault("hourly", []).append("hmis.lab.collection.flag_overdue")
for _k, _v in _tz.SCHEDULER_EVENTS.items():
	if _k == "cron":
		for _c, _ps in _v.items():
			scheduler_events["cron"].setdefault(_c, []).extend("hmis.tz.gate." + _tz_name(p) for p in _ps)
	else:
		scheduler_events.setdefault(_k, []).extend("hmis.tz.gate." + _tz_name(p) for p in _v)

# --------------------------------------------------------------------------- website
website_route_rules = [{"from_route": "/hmis-checkin", "to_route": "hmis_checkin"}]

jinja = {"methods": [
	"hmis.healthcare.doctype.diagnostic_report.diagnostic_report.diagnostic_report_print",
	"hmis.healthcare.utils.generate_barcodes",
	"hmis.healthcare.doctype.observation.observation.get_observations_for_medical_record",
	"hmis.api.token.qr_checkin_url", "hmis.ip.billing.hmis_ip_bill", "hmis.share.payout.hmis_share_statement"] + list(_tz.JINJA)}

# Tests run with: bench --site <site> run-tests --app hmis
before_tests = "hmis.tests.fixtures.before_tests"
