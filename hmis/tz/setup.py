"""Switch the Tanzania pack on: custom fields and property setters from hms_tz.

hms_tz created its fields through patches and through its own copies of Healthcare doctypes. HMIS
keeps the Healthcare definitions clean and adds those fields only when the pack is on:

* ``overlap_fields.json``: fields hms_tz had in its copies of 20 Healthcare doctypes (same field
  names, so data of a site that ran hms_tz shows up again);
* the hms_tz field / property-setter patches, run in their original order (they are idempotent).

Data-changing hms_tz patches are not run: a site moving from hms_tz already ran them.
"""

import json
import os

import frappe

FIELD_PATCHES = [
	"hmis.hms_tz.patches.custom_fields.hms_tz_custom_fields",
	"hmis.hms_tz.patches.property_setter.hms_tz_property_setter",
	"hmis.hms_tz.patches.custom_fields.custom_fields_fetching_values_from_his",
	"hmis.hms_tz.patches.property_setter.properties_for_values_fetched_from_his",
	"hmis.hms_tz.patches.custom_fields.followup_custom_field_on_coverage_plan_and_insurance_company",
	"hmis.hms_tz.patches.custom_fields.cash_limit_alert_custom_fields_on_company",
	"hmis.hms_tz.patches.custom_fields.reuse_lrpmt_items_custom_fields_on_encounter",
	"hmis.hms_tz.patches.custom_fields.custom_fields_for_lrpmt_template",
	"hmis.hms_tz.patches.custom_fields.reuse_previous_diagnosis_custom_fields_on_encounter",
	"hmis.hms_tz.patches.custom_fields.custom_fields_of_approval_number_for_lrpm_docs",
	"hmis.hms_tz.patches.custom_fields.create_department_custom_field_on_patient_referral",
	"hmis.hms_tz.patches.custom_fields.enable_auto_quantity_calculation_custom_field",
	"hmis.hms_tz.patches.custom_fields.edit_daily_limit_custom_field_on_patient_appointment",
	"hmis.hms_tz.patches.custom_fields.add_practitioner_name_on_ipd_cons_custom_field",
	"hmis.hms_tz.patches.property_setter.ed_section_property_setter",
	"hmis.hms_tz.patches.custom_fields.auto_set_pharmacy_on_encounter_custom_fields",
	"hmis.hms_tz.patches.custom_fields.validate_stock_items_settings_custom_fields",
	"hmis.hms_tz.patches.custom_fields.control_practitioner_to_take_other_encounters",
	"hmis.hms_tz.patches.custom_fields.create_and_arrange_drug_action_custom_fields",
	"hmis.hms_tz.patches.custom_fields.custom_fields_for_medication_class_validation_on_patient_encounter",
	"hmis.hms_tz.patches.custom_fields.custom_fields_for_medical_code",
	"hmis.hms_tz.patches.property_setter.referring_practitioner_on_patient_referrals",
	"hmis.hms_tz.patches.custom_fields.healthcare_package_field_on_pa_and_pe",
	"hmis.hms_tz.patches.property_setter.property_setter_for_discount_on_sales_invoice",
	"hmis.hms_tz.patches.custom_fields.custom_fields_for_discount_on_sales_invoice",
	"hmis.hms_tz.patches.custom_fields.custom_fields_for_healthcare_notes_template_on_clinical_procedure",
	"hmis.hms_tz.patches.custom_fields.limit_exceed_custom_field_on_lrpmt_childs",
	"hmis.hms_tz.patches.custom_fields.price_list_for_patien_encounter",
	"hmis.hms_tz.patches.custom_fields.allowed_price_list_for_medication",
	"hmis.hms_tz.patches.custom_fields.add_lab_tests_table_on_sample_collection",
	"hmis.hms_tz.patches.custom_fields.add_abbr_custom_field_lab_test_template",
	"hmis.hms_tz.patches.custom_fields.visit_types_for_zero_consultation_custom_fields",
	"hmis.hms_tz.patches.custom_fields.auto_set_pharmacy_from_hicp",
	"hmis.hms_tz.patches.property_setter.set_ready_only_for_invoiced_field",
	"hmis.hms_tz.patches.custom_fields.add_sales_invoice_number_on_inpatient_cons_and_beds",
	"hmis.hms_tz.patches.custom_fields.add_submitter_name_on_lrpm_docs_for_vc_purposes",
	"hmis.hms_tz.patches.custom_fields.send_sms_for_all_lab_results_per_encounter",
	"hmis.hms_tz.patches.custom_fields.allow_discharge_patient_with_pending_invoices",
	"hmis.hms_tz.patches.custom_fields.add_schemeid_on_patient",
	"hmis.hms_tz.patches.property_setter.read_only_and_hidden_property_for_patient_field_on_lrp_docs",
	"hmis.hms_tz.patches.custom_fields.add_inpatient_record_to_pythiotherapy_doctypes",
	"hmis.hms_tz.patches.custom_fields.auto_finalize_patient_encounter",
	"hmis.hms_tz.patches.custom_fields.auto_prescribe_items_on_patient_encounter",
	"hmis.hms_tz.patches.property_setter.additional_property_setters_for_hms_tz",
	"hmis.hms_tz.patches.custom_fields.additional_custom_fields_for_hms_tz",
	"hmis.hms_tz.patches.custom_fields.has_restricted_qty_for_dosage_form_and_prescription_dosage",
	"hmis.hms_tz.patches.custom_fields.stop_change_of_lrpmt_items_after_claim_submission",
	"hmis.hms_tz.patches.property_setter.set_only_once_appointment_property",
	"hmis.hms_tz.custom_fields.healthcare_insurance_subscription",
	"hmis.hms_tz.custom_fields.patient_encounter",
	"hmis.hms_tz.custom_fields.healthcare_settings",
]


def overlap_fields():
	with open(os.path.join(os.path.dirname(__file__), "overlap_fields.json")) as f:
		return json.load(f)


def _clean(fields):
	"""hms_tz passes some defaults as numbers and targets doctypes from other apps (e.g. Fees)."""
	out = {}
	for dt, rows in fields.items():
		for d in [dt] if isinstance(dt, str) else dt:
			if not frappe.db.exists("DocType", d):
				continue
			for r in rows if isinstance(rows, list) else [rows]:
				r = dict(r)
				for k in ("default", "description", "depends_on", "options"):
					if r.get(k) is not None and not isinstance(r[k], str):
						r[k] = str(r[k])
				if r.get("fieldtype") in ("Link", "Table", "Table MultiSelect") and r.get("options") and not frappe.db.exists("DocType", r["options"]):
					continue  # target belongs to an app that is not installed (e.g. csf_tz)
				out.setdefault(d, []).append(r)
	return out


class _Patched:
	"""Make hms_tz field patches tolerant: skip doctypes that are not installed, stringify defaults."""

	def __enter__(self):
		import frappe.custom.doctype.custom_field.custom_field as cf

		self.cf, self.orig_ccf, self.orig_ps = cf, cf.create_custom_fields, frappe.make_property_setter

		def ccf(fields, ignore_validate=False, update=True):
			return self.orig_ccf(_clean(fields), ignore_validate=True, update=update)

		def ps(args, *a, **kw):
			dt = args.get("doctype") if isinstance(args, dict) else None
			if dt and not frappe.db.exists("DocType", dt):
				return None
			return self.orig_ps(args, *a, **kw)

		import frappe.custom.doctype.property_setter.property_setter as psm

		self.psm, self.orig_mps = psm, psm.make_property_setter

		def mps(doctype, *a, **kw):
			if not frappe.db.exists("DocType", doctype):
				return None
			return self.orig_mps(doctype, *a, **kw)

		cf.create_custom_fields = ccf
		frappe.make_property_setter = ps
		psm.make_property_setter = mps
		return self

	def __exit__(self, *exc):
		self.cf.create_custom_fields = self.orig_ccf
		frappe.make_property_setter = self.orig_ps
		self.psm.make_property_setter = self.orig_mps
		return False


def enable():
	"""Idempotent; returns the field patches that failed (the rest still apply)."""
	failed = []
	with _Patched() as p:
		for path in FIELD_PATCHES:
			try:
				frappe.get_attr(path + ".execute")()
				frappe.db.commit()
			except Exception:
				frappe.db.rollback()
				failed.append((path, frappe.get_traceback()))
		fields = {}
		for dt, rows in overlap_fields().items():
			if not frappe.db.exists("DocType", dt):
				continue
			meta = frappe.get_meta(dt)
			fields[dt] = [dict(r, module="Hms Tz") for r in rows if not meta.has_field(r["fieldname"])]
		try:
			p.orig_ccf(_clean(fields), ignore_validate=True, update=True)
			frappe.db.commit()
		except Exception:
			frappe.db.rollback()
			failed.append(("overlap_fields", frappe.get_traceback()))
	remove_broken_links()
	for dt in fields:
		frappe.clear_cache(doctype=dt)
	if failed:
		frappe.log_error("Tanzania pack: some field patches failed", "\n\n".join(f"{p}\n{t}" for p, t in failed))
	return [p for p, _t in failed]


def remove_broken_links():
	"""Custom fields linking to doctypes that do not exist break every later save of that doctype."""
	for cf in frappe.get_all("Custom Field", filters={"fieldtype": ["in", ["Link", "Table", "Table MultiSelect"]]}, fields=["name", "options"]):
		if cf.options and not frappe.db.exists("DocType", cf.options):
			frappe.delete_doc("Custom Field", cf.name, ignore_permissions=True, force=True)
	frappe.db.commit()


def on_settings_update(doc, method=None):
	before = doc.get_doc_before_save()
	if doc.get("regency_workflow") and not (before and before.get("regency_workflow")):
		frappe.get_attr("hmis.regency.patches.custom_fields.add_reference_fields_on_sales_order.execute")()
	if doc.get("tanzania_pack") and not (before and before.get("tanzania_pack")):
		failed = enable()
		if failed:
			frappe.msgprint(frappe._("Tanzania pack is on. Some hms_tz field patches failed (see Error Log): {0}").format(", ".join(failed)))
		else:
			frappe.msgprint(frappe._("Tanzania pack is on: hms_tz fields and settings are installed."))


def after_migrate():
	from hmis.tz.gate import pack_on

	if pack_on():
		enable()
