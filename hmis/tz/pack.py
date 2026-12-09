"""Hooks of the Tanzania pack (from hms_tz), applied only when the pack is on.

These are the original hms_tz hooks with paths moved into HMIS. hooks.py registers each handler
through hmis.tz.gate, which skips it unless HMIS Settings > Enable Tanzania Pack is on and the
document's company is in Tanzania. Client scripts check frappe.boot.hmis_tanzania themselves.
"""

# hms_tz also hooked Delivery Note on_update_after_submit to a function it never defined; left out.
DOC_EVENTS = {'Clinical Procedure': {'before_submit': 'hmis.nhif.api.clinical_procedure.before_submit',
                        'on_submit': 'hmis.nhif.api.clinical_procedure.on_submit',
                        'validate': 'hmis.nhif.api.clinical_procedure.validate'},
 'Delivery Note': {'after_insert': 'hmis.nhif.api.delivery_note.after_insert',
                   'before_submit': 'hmis.nhif.api.delivery_note.before_submit',
                   'on_cancel': 'hmis.nhif.api.delivery_note.on_cancel',
                   'on_submit': 'hmis.nhif.api.delivery_note.on_submit',
                   'onload': 'hmis.nhif.api.delivery_note.onload',
                   'validate': 'hmis.nhif.api.delivery_note.validate'},
 'Healthcare Insurance Subscription': {'before_cancel': 'hmis.nhif.api.insurance_subscription.on_cancel',
                                       'before_insert': 'hmis.nhif.api.insurance_subscription.before_insert',
                                       'on_submit': 'hmis.nhif.api.insurance_subscription.on_submit',
                                       'on_update_after_submit': 'hmis.nhif.api.insurance_subscription.on_update_after_submit',
                                       'validate': 'hmis.nhif.api.insurance_subscription.validate'},
 'Healthcare Service Order': {'before_insert': 'hmis.nhif.api.service_order.set_missing_values'},
 'Inpatient Record': {'after_insert': 'hmis.nhif.api.inpatient_record.after_insert', 'validate': 'hmis.nhif.api.inpatient_record.validate'},
 'Lab Test': {'after_insert': 'hmis.nhif.api.lab_test.after_insert',
              'before_submit': 'hmis.nhif.api.lab_test.before_submit',
              'on_cancel': 'hmis.nhif.api.lab_test.on_cancel',
              'on_submit': 'hmis.nhif.api.lab_test.on_submit',
              'on_trash': 'hmis.nhif.api.lab_test.on_trash',
              'validate': 'hmis.nhif.api.lab_test.validate'},
 'Patient': {'after_insert': 'hmis.nhif.api.patient.after_insert', 'validate': 'hmis.nhif.api.patient.validate'},
 'Patient Encounter': {'after_insert': 'hmis.nhif.api.patient_encounter.after_insert',
                       'before_insert': 'hmis.nhif.api.patient_encounter.before_insert',
                       'before_submit': 'hmis.nhif.api.patient_encounter.before_submit',
                       'on_submit': 'hmis.nhif.api.patient_encounter.on_submit',
                       'on_trash': 'hmis.nhif.api.patient_encounter.on_trash',
                       'validate': 'hmis.nhif.api.patient_encounter.on_submit_validation'},
 'Practitioner Availability': {'on_trash': 'hmis.nhif.api.practitioner_availability.on_trash',
                               'validate': 'hmis.nhif.api.practitioner_availability.validate'},
 'Prescription Dosage': {'before_insert': 'hmis.nhif.api.prescription_dosage.before_insert'},
 'Radiology Examination': {'before_save': 'hmis.nhif.api.radiology_examination.before_save',
                           'before_submit': 'hmis.nhif.api.radiology_examination.before_submit',
                           'on_cancel': 'hmis.nhif.api.radiology_examination.on_cancel',
                           'on_submit': 'hmis.nhif.api.radiology_examination.on_submit',
                           'validate': 'hmis.nhif.api.radiology_examination.validate'},
 'Sales Invoice': {'before_submit': 'hmis.nhif.api.sales_invoice.before_submit',
                   'on_submit': 'hmis.nhif.api.sales_invoice.on_submit',
                   'validate': 'hmis.nhif.api.sales_invoice.validate'},
 'Vital Signs': {'on_submit': 'hmis.nhif.api.patient_appointment.make_encounter'}}

SCHEDULER_EVENTS = {'cron': {'*/10 * * * *': ['hmis.nhif.api.healthcare_utils.create_invoiced_items_if_not_created'],
          '0 3 * * *': ['hmis.nhif.api.healthcare_utils.auto_finalize_patient_encounters'],

          '1 0 * * *': ['hmis.nhif.api.healthcare_utils.auto_submit_nhif_patient_claim'],
          '30 2 * * *': ['hmis.nhif.api.healthcare_utils.delete_or_cancel_draft_document']},
 'daily': ['hmis.nhif.api.inpatient_record.daily_update_inpatient_occupancies'],
 'hourly': ['hmis.nhif.api.healthcare_utils.set_uninvoiced_so_closed']}

DOCTYPE_JS = {'Clinical Procedure': 'nhif/api/clinical_procedure.js',
 'Company': 'nhif/api/company.js',
 'Delivery Note': 'nhif/api/delivery_note.js',
 'Healthcare Insurance Company': 'nhif/api/insurance_company.js',
 'Healthcare Insurance Subscription': 'nhif/api/insurance_subscription.js',
 'Healthcare Service Order': 'nhif/api/service_order.js',
 'Healthcare Service Unit': 'nhif/api/service_unit.js',
 'Inpatient Record': 'nhif/api/inpatient_record.js',
 'Lab Test': 'nhif/api/lab_test.js',
 'Medical Department': 'nhif/api/medical_department.js',
 'Patient': 'nhif/api/patient.js',
 'Patient Encounter': 'nhif/api/patient_encounter.js',
 'Radiology Examination': 'nhif/api/radiology_examination.js',
 'Sales Invoice': 'nhif/api/sales_invoice.js',
 'Sales Order': 'nhif/api/sales_order.js',
 'Therapy Plan': 'nhif/api/therapy_plan.js',
 'Vital Signs': 'nhif/api/vital_signs.js'}

DOCTYPE_LIST_JS = {'Therapy Plan': ['nhif/api/therapy_plan_list.js']}

JINJA = ['hmis.nhif.api.healthcare_utils.get_item_rate']


# regency (customer customisation, generalised): on when HMIS Settings > regency_workflow is on
REGENCY_DOC_EVENTS = {
    "Patient Encounter": {"on_submit": "hmis.regency.api.patient_encounter.on_submit"},
    "Sales Invoice": {
        "before_insert": "hmis.regency.api.sales_invoice.before_insert",
        "validate": "hmis.regency.api.sales_invoice.validate",
        "before_submit": "hmis.regency.api.sales_invoice.before_submit",
    },
    "Delivery Note": {
        "after_insert": "hmis.regency.api.delivery_note.after_insert",
        "on_submit": "hmis.regency.api.delivery_note.on_submit",
    },
    "Sales Order": {
        "validate": "hmis.regency.api.sales_order.validate",
        "before_submit": "hmis.regency.api.sales_order.before_submit",
    },
}


# rules hms_tz kept inside its copies of Healthcare doctypes that follow NHIF coverage
TZ_EXTRA_DOC_EVENTS = {
    "Therapy Plan": {"before_insert": "hmis.tz.handlers.therapy_plan_before_insert", "after_insert": "hmis.tz.handlers.therapy_plan_after_insert"},
}
