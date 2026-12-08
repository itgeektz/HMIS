# Adapted from hms_tz (Aakvatech, MIT licence; see NOTICE.md).
# -*- coding: utf-8 -*-
# Copyright (c) 2021, Aakvatech and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.utils import nowdate, nowtime, get_url_to_form
from hmis.nhif.api.patient_appointment import get_mop_amount
from hmis.nhif.api.patient_encounter import (
    create_healthcare_docs_from_name,
    validate_patient_balance_vs_patient_costs,
)
from hmis.nhif.api.patient_appointment import get_discount_percent
from erpnext.accounts.party import get_party_account
from erpnext.accounts.doctype.sales_invoice.sales_invoice import get_bank_cash_account
from hmis.nhif.api.healthcare_utils import (
    get_item_rate,
    get_item_price,
    get_healthcare_service_order_to_invoice,
    get_warehouse_from_service_unit,
    validate_nhif_patient_claim_status,
)
import json


def validate(doc, method):
    set_beds_price(doc)
    validate_inpatient_occupancies(doc)
    if not doc.insurance_subscription:
        validate_inpatient_balance_vs_inpatient_cost(doc.patient, doc.patient_appointment, doc.name)


def validate_inpatient_occupancies(doc):
    if doc.is_new():
        return
    old_doc = frappe.get_doc(doc.doctype, doc.name)
    count = 0
    for old_row in old_doc.inpatient_occupancies:
        count += 1
        if not old_row.is_confirmed:
            continue
        valid = True
        row = doc.inpatient_occupancies[count - 1]
        if str(row.check_in) != str(old_row.check_in):
            valid = False
        if str(row.check_out) != str(old_row.check_out):
            valid = False
        if str(row.amount) != str(old_row.amount):
            valid = False
        if row.left != old_row.left:
            valid = False
        if row.service_unit != old_row.service_unit:
            valid = False
        if not valid:
            frappe.msgprint(
                _(
                    "In Inpatient Occupancy line '{0}' has been invoiced. It should not be modified or deleted"
                ).format(old_row.idx)
            )


def daily_update_inpatient_occupancies():
    occupancies = frappe.get_all("Inpatient Record", filters={"status": "Admitted"})

    for item in occupancies:
        try:
            doc = frappe.get_doc("Inpatient Record", item.name)
            occupancies_len = len(doc.inpatient_occupancies)
            if occupancies_len > 0:
                last_row = doc.inpatient_occupancies[occupancies_len - 1]
                if not last_row.left:
                    last_row.left = 1
                    last_row.check_out = nowdate()
                    new_row = doc.append("inpatient_occupancies", {})
                    new_row.check_in = nowdate()
                    new_row.left = 0
                    new_row.service_unit = last_row.service_unit
                    doc.save(ignore_permissions=True)
                    frappe.db.commit()
        except Exception:
            frappe.log_error(frappe.get_traceback(), str("Daily Update Beds"))
            continue


@frappe.whitelist()
def confirmed(company, appointment, insurance_company=None):
    if insurance_company and "NHIF" in insurance_company:
        return validate_nhif_patient_claim_status(
            "Inpatient Record",
            company,
            appointment,
            insurance_company,
            "inpatient_record",
        )


def create_delivery_note(encounter, item_code, item_rate, warehouse, row, practitioner):
    insurance_subscription = encounter.insurance_subscription
    insurance_company = encounter.insurance_company
    if not insurance_subscription:
        return

    # apply discount if it is available on Heathcare Insurance Company
    discount_percent = 0
    if insurance_company and "NHIF" not in insurance_company:
        discount_percent = get_discount_percent(insurance_company)

    items = []
    item = frappe.new_doc("Delivery Note Item")
    item.item_code = item_code
    # item.item_name = item_name
    item.warehouse = warehouse
    item.qty = 1
    item.rate = item_rate - (item_rate * (discount_percent / 100))
    item.reference_doctype = row.doctype
    item.reference_name = row.name
    item.description = "For Inpatient Record {0}".format(row.parent)
    items.append(item)

    doc = frappe.get_doc(
        dict(
            doctype="Delivery Note",
            posting_date=nowdate(),
            posting_time=nowtime(),
            set_warehouse=warehouse,
            company=encounter.company,
            customer=frappe.get_cached_value(
                "Healthcare Insurance Company", insurance_company, "customer"
            ),
            currency=frappe.get_cached_value(
                "Company", encounter.company, "default_currency"
            ),
            items=items,
            reference_doctype=row.parenttype,
            reference_name=row.parent,
            patient=encounter.patient,
            patient_name=encounter.patient_name,
            healthcare_service_unit=row.service_unit,
            healthcare_practitioner=practitioner,
        )
    )
    doc.flags.ignore_permissions = True
    doc.set_missing_values()
    doc.insert(ignore_permissions=True)
    doc.submit()
    if doc.get("name"):
        frappe.msgprint(
            _("Delivery Note {0} created successfully.").format(frappe.bold(doc.name))
        )
        return doc.get("name")


def set_beds_price(self):
    if not self.inpatient_occupancies:
        return

    # apply discount if it is available on Heathcare Insurance Company
    discount_percent = 0
    if self.insurance_company and "NHIF" not in self.insurance_company:
        discount_percent = get_discount_percent(self.insurance_company)

    for bed in self.inpatient_occupancies:
        if bed.amount == 0:
            if self.insurance_subscription:
                service_unit_type = frappe.get_cached_value(
                    "Healthcare Service Unit", bed.service_unit, "service_unit_type"
                )
                item_code = frappe.get_cached_value(
                    "Healthcare Service Unit Type", service_unit_type, "item_code"
                )
                item_price = get_item_rate(
                    item_code, self.company, self.insurance_subscription
                )
                bed.amount = item_price - (item_price * (discount_percent / 100))
                if discount_percent > 0:
                    bed.hms_tz_is_discount_applied = 1
                payment_type = "Insurance"
            else:
                mode_of_payment = frappe.get_value(
                    "Patient Encounter", self.admission_encounter, "mode_of_payment"
                )
                service_unit_type = frappe.get_cached_value(
                    "Healthcare Service Unit", bed.service_unit, "service_unit_type"
                )
                item_code = frappe.get_cached_value(
                    "Healthcare Service Unit Type", service_unit_type, "item_code"
                )
                bed.amount = get_mop_amount(
                    item_code, mode_of_payment, self.company, self.patient
                )
                payment_type = mode_of_payment
            frappe.msgprint(
                _("{3} Bed prices set for {0} as of {1} for amount {2}").format(
                    item_code, str(bed.check_in), str(bed.amount), payment_type
                )
            )


def after_insert(doc, method):
    create_healthcare_docs_from_name(doc.admission_encounter)


@frappe.whitelist()
def make_deposit(
    inpatient_record,
    deposit_amount,
    mode_of_payment,
    reference_number=None,
    reference_date=None,
):
    if float(deposit_amount) <= 0:
        frappe.throw(_("<b>Deposit amount cannot be less than or equal to zero</b>"))

    if not mode_of_payment:
        frappe.throw(_("The mode of payment is required"))

    if frappe.get_value("Mode of Payment", mode_of_payment, "type") != "Cash":
        if not reference_number:
            frappe.throw(
                _(
                    "The reference number is required, since the mode of payment is not cash"
                )
            )
        if not reference_date:
            frappe.throw(
                _(
                    "The reference date is required, since the mode of payment is not cash"
                )
            )

    inpatient_record_doc = frappe.get_doc("Inpatient Record", inpatient_record)
    if inpatient_record_doc.insurance_subscription:
        frappe.throw(_("You cannot make deposit for insurance patient"))

    customer = frappe.get_cached_value(
        "Patient", inpatient_record_doc.patient, "customer"
    )

    try:
        payment = frappe.new_doc("Payment Entry")
        payment.posting_date = nowdate()
        payment.payment_type = "Receive"
        payment.party_type = "Customer"
        payment.party = customer
        payment.company = inpatient_record_doc.company
        payment.mode_of_payment = str(mode_of_payment)
        payment.paid_from = get_party_account(
            "Customer", customer, inpatient_record_doc.company
        )
        payment.paid_to = get_bank_cash_account(
            mode_of_payment, inpatient_record_doc.company
        )["account"]
        payment.paid_amount = float(deposit_amount)
        payment.received_amount = float(deposit_amount)
        payment.source_exchange_rate = 1
        payment.target_exchange_rate = 1
        payment.reference_no = reference_number
        payment.reference_date = reference_date
        payment.setup_party_account_field()
        payment.set_missing_values()
        payment.save()
        payment.reload()
        payment.submit()
        url = get_url_to_form(payment.doctype, payment.name)
        frappe.msgprint(
            "Payment Entry: <a href='{0}'>{1}</a> for Deposit is created successful".format(
                url, frappe.bold(payment.name)
            )
        )
        return payment.name
    except Exception as e:
        frappe.msgprint(_(f"Error: <b>{e}</b>"))
        return False


@frappe.whitelist()
def create_sales_invoice(args):
    args = frappe._dict(json.loads(args))
    patient_encounter_list = frappe.get_all(
        "Patient Encounter",
        filters={
            "docstatus": 1,
            "patient": args.patient,
            "appointment": args.appointment_no,
            "inpatient_record": args.inpatient_record,
        },
        fields=["name", "inpatient_record"],
    )
    if len(patient_encounter_list) == 0:
        frappe.msgprint(
            _(
                f"No Patient Encounters found for this Inpatient Record: <b>{args.inpatient_record}</b> and Patient Appointment: <b>{args.appointment_no}</b>"
            )
        )
        return False

    services = get_healthcare_service_order_to_invoice(
        patient=args.patient,
        company=args.company,
        patient_encounter_list=patient_encounter_list,
    )
    if len(services) == 0:
        frappe.msgprint(
            _(
                f"No Healthcare Services found for this Inpatient Record: <b>{args.inpatient_record}</b> and Patient Appointment: <b>{args.appointment_no}</b>"
            )
        )
        return False

    invoice_doc = frappe.new_doc("Sales Invoice")
    invoice_doc.patient = args.patient
    invoice_doc.customer = frappe.get_cached_value("Patient", args.patient, "customer")
    invoice_doc.company = args.company
    mode_of_payment = frappe.get_value(
        "Patient Encounter", patient_encounter_list[0].name, "mode_of_payment"
    )
    price_list = frappe.get_cached_value(
        "Mode of Payment", mode_of_payment, "price_list"
    )

    for service in services:
        item = invoice_doc.append("items", {})
        item.item_code = service.get("service")
        item.qty = service.get("qty")
        item.rate = get_item_price(service.get("service"), price_list, args.company)
        item.amount = item.rate * item.qty
        item.reference_dt = service.get("reference_type")
        item.reference_dn = service.get("reference_name")
        if item.reference_dt == "Drug Prescription":
            item.healthcare_service_unit = frappe.get_value(
                service.get("reference_type"),
                service.get("reference_name"),
                "healthcare_service_unit",
            )
            item.warehouse = get_warehouse_from_service_unit(
                item.healthcare_service_unit
            )

    invoice_doc.enabled_auto_create_delivery_notes = 0
    invoice_doc.is_pos = 0
    invoice_doc.allocate_advances_automatically = 1
    invoice_doc.set_missing_values()
    invoice_doc.set_taxes()
    invoice_doc.save()

    return invoice_doc.name


@frappe.whitelist()
def validate_inpatient_balance_vs_inpatient_cost(
    patient, patient_appointment, inpatient_record
):
    patient_encounters = frappe.get_all(
        "Patient Encounter",
        filters={
            "patient": patient,
            "appointment": patient_appointment,
            "inpatient_record": inpatient_record,
        },
        fields=["name"],
        order_by="encounter_date desc",
        pluck="name",
    )
    if not patient_encounters or len(patient_encounters) == 0:
        return

    encounter_doc = frappe.get_doc("Patient Encounter", patient_encounters[0])
    validate_patient_balance_vs_patient_costs(
        encounter_doc, encounters=patient_encounters
    )
    return True

@frappe.whitelist()
def reset_admission_scheduled(args):
    args = frappe._dict(json.loads(args))
    inpatient_encounters = frappe.db.get_list(
        "Patient Encounter", filters={"appointment": args.appointment,"company":args.company}, 
        fields=["name","inpatient_record","inpatient_status"],
    )
    if not inpatient_encounters:
        frappe.msgprint(
            _("No Inpatient Encounter found for this Patient Appointment: <b>{0}</b>").format(args.appointment)
        )
    else:
        for encounter in inpatient_encounters:
            frappe.db.set_value(
                "Patient Encounter", encounter.name, "inpatient_status", ""
            )
            frappe.db.set_value(
                "Patient Encounter", encounter.name, "inpatient_record", ""
            )
            frappe.msgprint(_('Encounter is updated'))
            frappe.db.commit()
    
    frappe.db.set_value("Inpatient Record", args.inpatient_record, "status", "Admission Cancelled")
    frappe.db.set_value("Inpatient Record", args.inpatient_record, "docstatus", 2)
    frappe.db.set_value("Patient Appointment", args.appointment, "inpatient_record", "")
    frappe.msgprint(_("Patient Appointment reset done"))
    frappe.db.set_value("Patient", args.patient, "inpatient_record", "")
    frappe.db.set_value("Patient", args.patient, "inpatient_status", "")
    frappe.msgprint(_("Patient's Inpatient status reset done"))
    frappe.msgprint(_("Inpatient Record has been Cancelled"))
    return "Admission Scheduled Revoked"

@frappe.whitelist()    
def reset_discharge_scheduled(args):
    args = frappe._dict(json.loads(args))
    inpatient_occupancy = frappe.get_all(
        "Inpatient Occupancy",
        filters={"parent": args.inpatient_record},
        fields=["name", "check_out","idx","service_unit","left","check_in"],
        order_by="idx DESC",
        limit_page_length=1
        )
    reset_bed_status(inpatient_occupancy[0])
    inpatient_encounters = frappe.db.get_list(
        "Patient Encounter", 
        filters={
            "appointment": args.appointment,
            "company":args.company,
            "inpatient_record":args.inpatient_record,
            "inpatient_status": "Discharge Scheduled",
            }, 
        fields=["name","inpatient_record","inpatient_status","encounter_type","finalized"],
    )
    if not inpatient_encounters:
        frappe.msgprint(
            _("No Inpatient Encounter found for this Patient Appointment: <b>{0}</b>").format(args.appointment)
        )
    else:
        for encounter in inpatient_encounters:
            if encounter.inpatient_status == 'Discharge Scheduled':
                frappe.db.set_value(
                    "Patient Encounter", encounter.name, "inpatient_status", "Admitted"
                )
                frappe.db.set_value(
                    "Patient Encounter", encounter.name, "encounter_type", "Ongoing"
                )
                frappe.db.set_value(
                    "Patient Encounter", encounter.name, "finalized", 0
                )
            frappe.db.commit()

        frappe.msgprint('The Encounter status has been reverted successfully.')
    frappe.db.set_value("Patient", args.patient, "inpatient_status", "Admitted")
    fields = [
        "discharge_ordered_date","followup_date","discharge_instructions",
        "discharge_note","medication","on_examination","discharge_encounter",
        "discharge_practitioner","discharge_type"
            ]
    reset_ip_fields(args.inpatient_record, fields)
    frappe.db.set_value(
        "Inpatient Record", args.inpatient_record, "status", "Admitted"
    )
    frappe.db.commit()
    frappe.msgprint('The Discharge Schedule has been reverted successfully to <b>Admitted</b>')
    return "Discharge Scheduled Revoked"
    
def reset_ip_fields(inpatient_record, fields):
    inpatient_record = frappe.get_doc("Inpatient Record", inpatient_record)
    for key in fields:
        inpatient_record.set(key, None)
    inpatient_record.save(ignore_permissions=True)
    return

def reset_bed_status(inpatient_occupancy):
    hsu = frappe.get_doc(
                    "Healthcare Service Unit", inpatient_occupancy.service_unit
                )
    if hsu.occupancy_status == 'Vacant':
        if inpatient_occupancy.left == 1 or inpatient_occupancy.check_out:
                frappe.db.set_value("Inpatient Occupancy",inpatient_occupancy.name,'left',0)
                frappe.db.set_value("Inpatient Occupancy",inpatient_occupancy.name,'check_out',None)
                hsu.occupancy_status = "Occupied"
                hsu.save(ignore_permissions=True)
        frappe.db.commit()        
    else:
        frappe.throw("This bed is already occupied and cannot revert the discharge schedule unless revert the bed to vacant")    
    return frappe.msgprint(_('Bed Status Resetted'))

@frappe.whitelist()
def reset_admission(args):
    args = frappe._dict(json.loads(args))
    if frappe.get_value("Patient Appointment",args.appointment,'mode_of_payment'):
        frappe.throw(_("The cash patient admission cannot be resetted.Please dischargge and continue"))
    no_of_ips = len(args.inpatient_occupancies)
    if no_of_ips > 1:
        frappe.throw(
            _("You cannot reset admission with multiple Occupancies.Inpatient Record: <b>{0}</b> and Patient Appointment: <b>{1}</b>").format(args.inpatient_record, args.appointment)
        )
        return False
    elif no_of_ips == 1:
        inpatient_occupancy = args.inpatient_occupancies[0]
        frappe.db.set_value("Healthcare Service Unit", inpatient_occupancy.service_unit,'occupancy_status','Vacant')
        inpatient_encounters = frappe.db.get_list(
            "Patient Encounter", filters={"appointment": args.appointment,"inpatient_record":args.inpatient_record,"company":args.company}, 
            fields=["name","inpatient_record","inpatient_status"],
        )
        inpatient_labs = frappe.db.get_list(
            "Patient Encounter", filters={"inpatient_record": args.inpatient_record,"company":args.company}, 
            fields=["name","inpatient_record","inpatient_service_unit","inpatient_service_unit_type"],
        )
        inpatient_procedures = frappe.db.get_list(
            "Patient Encounter", filters={"inpatient_record": args.inpatient_record,"company":args.company}, 
            fields=["name","inpatient_record"],
        )
        inpatient_radiologies = frappe.db.get_list(
            "Patient Encounter", filters={"inpatient_record": args.inpatient_record,"company":args.company}, 
            fields=["name","inpatient_record"],
        )
        inpatient_therapies = frappe.db.get_list(
            "Patient Encounter", filters={"inpatient_record": args.inpatient_record,"company":args.company}, 
            fields=["name","inpatient_record"],
        )
        delivery_notes = frappe.db.get_list(
            "Delivery Note", filters={"inpatient_record": args.inpatient_record,"company":args.company}, 
            fields=["name","inpatient_record"],
        )
        frappe.db.set_value("Inpatient Record", args.inpatient_record, "status", "Admission Cancelled")
        frappe.db.set_value("Patient", args.patient, "inpatient_status", "")
        frappe.db.set_value("Patient", args.patient, "inpatient_record", "")
        frappe.db.set_value("Patient Appointment", args.appointment, "inpatient_record", "")
        if not inpatient_encounters:
            frappe.msgprint(
                _("No Inpatient Encounter found for this Patient Appointment: <b>{0}</b>").format(args.appointment)
            )
        else:
            for encounter in inpatient_encounters:
                frappe.db.set_value(
                    "Patient Encounter", encounter.name, "inpatient_status", ""
                )
                frappe.db.set_value(
                    "Patient Encounter", encounter.name, "inpatient_record", ""
                )
        if inpatient_labs:
            for lab in inpatient_labs:
                if lab.inpatient_record:
                    frappe.db.set_value(
                        "Patient Encounter", lab.name, "inpatient_record", ""
                    )
                    frappe.db.set_value(
                        "Patient Encounter", lab.name, "inpatient_service_unit", ""
                    )
                    
                    frappe.db.set_value(
                        "Patient Encounter", lab.name, "inpatient_service_unit_type", ""
                    )
        if delivery_notes:
            for dv in delivery_notes:
                if dv.inpatient_record:
                    frappe.db.set_value(
                        "Patient Encounter", dv.name, "inpatient_record", ""
                    )
                    frappe.db.set_value(
                        "Patient Encounter", dv.name, "inpatient_service_unit", ""
                    )
                    frappe.db.set_value(
                        "Patient Encounter", dv.name, "inpatient_service_unit_type", ""
                    )
        if inpatient_procedures:
            for procedure in inpatient_procedures:
                if procedure.inpatient_record:
                    frappe.db.set_value(
                        "Patient Encounter", procedure.name, "inpatient_record", ""
                    )
        if inpatient_radiologies:
            for radiology in inpatient_radiologies:
                if radiology.inpatient_record:
                    frappe.db.set_value(
                        "Patient Encounter", radiology.name, "inpatient_record", ""
                    )
        if inpatient_therapies:
            for therapy in inpatient_therapies:
                if therapy.inpatient_record:
                    frappe.db.set_value(
                        "Patient Encounter", therapy.name, "inpatient_record", ""
                    )
                if frappe.get_all("Therapy Sessions", filters={"parent": therapy.name,}):
                    frappe.db.set_value(
                        "Patient Encounter", therapy.name, "inpatient_record", ""
                    )
    frappe.db.commit()
    return frappe.msgprint('Successfully resetted entire Admission to Admission Schedule. Please Reset admission schedule for further go.')