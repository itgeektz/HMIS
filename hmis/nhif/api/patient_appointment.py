# Adapted from hms_tz (Aakvatech, MIT licence; see NOTICE.md).
# -*- coding: utf-8 -*-
# Copyright (c) 2020, Aakvatech and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from hmis.hms_tz.overlap_src.patient_appointment.patient_appointment import (
    get_appointment_item,
)
from hmis.healthcare.doctype.healthcare_settings.healthcare_settings import (
    get_receivable_account,
)
from frappe.model.mapper import get_mapped_doc
from hmis.nhif.api.token import get_nhifservice_token
import json
import requests
from hmis.nhif.doctype.nhif_product.nhif_product import add_product
from hmis.nhif.doctype.nhif_scheme.nhif_scheme import add_scheme
from hmis.nhif.doctype.nhif_response_log.nhif_response_log import add_log
from hmis.nhif.api.healthcare_utils import get_item_rate
from frappe.utils import date_diff, getdate, nowdate
from hmis.hms_tz.overlap_src.patient.patient import create_customer
from hmis.tz.compat import console
from hmis.hms_tz.utils import check_fee_validity,manage_fee_validity
from hmis.healthcare.doctype.fee_validity.fee_validity import create_fee_validity


def before_insert(doc, method):
    if doc.inpatient_record:
        frappe.throw(
            _(
                "You cannot create an appointment for a patient already admitted.<br>First <b>discharge the patient</b> and then create the appointment."
            )
        )

    patient_doc = frappe.get_cached_doc("Patient", doc.patient)
    if not patient_doc.customer:
        create_customer(patient_doc)


@frappe.whitelist()
def get_insurance_amount(
    insurance_subscription,
    billing_item,
    company,
    insurance_company,
    has_no_consultation_charges=False,
):
    # SHM Rock: 202
    if has_no_consultation_charges:
        return 0, 0

    item_price = get_item_rate(
        billing_item, company, insurance_subscription, insurance_company
    )

    discount_percent = 0
    if insurance_company and "NHIF" not in insurance_company:
        discount_percent = get_discount_percent(insurance_company)

        amount = item_price - (item_price * (discount_percent / 100))

        return amount, discount_percent
    
    return item_price, discount_percent


@frappe.whitelist()
def get_mop_amount(billing_item, mop=None, company=None, patient=None):
    price_list = None
    if mop:
        price_list = frappe.get_cached_value("Mode of Payment", mop, "price_list")
    if not price_list and patient:
        price_list = get_default_price_list(patient)
    if not price_list:
        frappe.throw(_("Please set Price List in Mode of Payment"))
    return get_item_price(billing_item, price_list, company)


def get_default_price_list(patient):
    price_list = None
    price_list = frappe.get_cached_value("Patient", patient, "default_price_list")
    if not price_list:
        customer = frappe.get_cached_value("Patient", patient, "customer")
        if customer:
            price_list = frappe.get_cached_value(
                "Customer", customer, "default_price_list"
            )
    if not price_list:
        customer_group = frappe.get_cached_value("Customer", customer, "customer_group")
        frappe.get_cached_value("Customer Group", customer_group, "default_price_list")
    if not price_list:
        if frappe.db.exists("Price List", "Standard Selling"):
            price_list = "Standard Selling"
    return price_list


def get_item_price(item_code, price_list, company):
    price = 0
    company_currency = frappe.get_cached_value("Company", company, "default_currency")
    item_prices_data = frappe.get_all(
        "Item Price",
        fields=["item_code", "price_list_rate", "currency"],
        filters={
            "price_list": price_list,
            "item_code": item_code,
            "currency": company_currency,
        },
        order_by="valid_from desc",
    )
    if len(item_prices_data):
        price = item_prices_data[0].price_list_rate
    return price


@frappe.whitelist()
def invoice_appointment(name):
    appointment_doc = frappe.get_doc("Patient Appointment", name)
    #set_follow_up(appointment_doc, "invoice_appointment")
    if appointment_doc.mode_of_payment:
        appointment_doc.has_no_consultation_charges = 1 if appointment_doc.appointment_type in ["Health Checkup","Dialysis","Chemotherapy","Physiotherapy"] else 0
    else:
        appointment_doc.has_no_consultation_charges = frappe.get_cached_value("Appointment Type",appointment_doc.appointment_type,"has_no_consultation_charges")
    if appointment_doc.has_no_consultation_charges == 1 or appointment_doc.follow_up == 1:
        make_next_doc(appointment_doc, "validate", from_hook=False)
        return "true"
    if appointment_doc.billing_item:
        if appointment_doc.mode_of_payment:
            appointment_doc.paid_amount = get_mop_amount(
                appointment_doc.billing_item,
                appointment_doc.mode_of_payment,
                appointment_doc.company,
                appointment_doc.patient,
            )
        else:
            # TODO to be removed since on creating sales invoice we don't need insurance amount
            appointment_doc.paid_amount, discount_percent = get_insurance_amount(
                appointment_doc.insurance_subscription,
                appointment_doc.billing_item,
                appointment_doc.company,
                appointment_doc.insurance_company,
                appointment_doc.has_no_consultation_charges,
            )
            if discount_percent > 0:
                appointment_doc.hms_tz_is_discount_applied = 1
        appointment_doc.save()
        appointment_doc.reload()
    automate_invoicing = 0
    if (
        not automate_invoicing
        and not appointment_doc.insurance_subscription
        and appointment_doc.mode_of_payment
        and not appointment_doc.invoiced
        and not appointment_doc.ref_sales_invoice
        and not appointment_doc.follow_up
    ):
        sales_invoice = frappe.new_doc("Sales Invoice")
        sales_invoice.patient = appointment_doc.patient
        sales_invoice.customer = frappe.get_cached_value(
            "Patient", appointment_doc.patient, "customer"
        )
        sales_invoice.appointment = appointment_doc.name
        sales_invoice.due_date = getdate()
        sales_invoice.company = appointment_doc.company
        sales_invoice.debit_to = get_receivable_account(appointment_doc.company)
        sales_invoice.healthcare_service_unit = appointment_doc.service_unit
        sales_invoice.healthcare_practitioner = appointment_doc.practitioner

        item = sales_invoice.append("items", {})
        item = get_appointment_item(appointment_doc, item)
        item.rate = appointment_doc.paid_amount
        item.amount = appointment_doc.paid_amount

        # Add payments if payment details are supplied else proceed to create invoice as Unpaid
        if appointment_doc.mode_of_payment and appointment_doc.paid_amount:
            sales_invoice.is_pos = 1
            payment = sales_invoice.append("payments", {})
            payment.mode_of_payment = appointment_doc.mode_of_payment
            payment.amount = appointment_doc.paid_amount

        sales_invoice.set_taxes()
        sales_invoice.set_missing_values(for_validate=True)
        sales_invoice.flags.ignore_mandatory = True
        sales_invoice.save(ignore_permissions=True)
        sales_invoice.calculate_taxes_and_totals()
        sales_invoice.save(ignore_permissions=True)
        sales_invoice.submit()
        frappe.msgprint(_("Sales Invoice {0} created".format(sales_invoice.name)))
        appointment_doc = frappe.get_doc("Patient Appointment", appointment_doc.name)
        appointment_doc.ref_sales_invoice = sales_invoice.name
        appointment_doc.invoiced = 1
        appointment_doc.db_update()
        make_next_doc(appointment_doc, "validate", from_hook=False)
        return "true"


@frappe.whitelist()
def get_consulting_charge_item(appointment_type, practitioner,coverage_plan_name=None,insurance_company=None,inpatient_record=None):
    charge_item = ""
    field_name = (
        "inpatient_visit_charge_item" if inpatient_record else "op_consulting_charge_item"
    )
    consultant_category= frappe.db.get_value(
        "Healthcare Practitioner", practitioner, field_name
    )
    if appointment_type == "Follow up Visit" and "NHIF" in insurance_company and not inpatient_record:
        scheme_id = frappe.get_cached_value(
            "Healthcare Insurance Coverage Plan", coverage_plan_name, "nhif_scheme_id"
        )
        if appointment_type == "Follow up Visit" and scheme_id in ['1001','4001','5001','6001','8001',]:
            if consultant_category in ['Specialist Consultation','Specialist/Super specialist',]:
                charge_item = 'Specialist follow up consultation fee'
                return charge_item
            if consultant_category == 'Super Specialist Consultation':
                charge_item = 'Super specialist follow up consultation fee'
                return charge_item
            if consultant_category in ['General Practitioner Consultation','General Practitioner Consultation(Dental)',]:
                charge_item = 'Medical Officer/Dental Surgeon follow up consultation fee'
                return charge_item
    if appointment_type in ['Normal Visit','Emergency','Referral from Other Hospital',] and coverage_plan_name in ['NH015~SUPPL OPTION 1','NH016~SUPPL OPTION 2','NH017~SUPPL OPTION 3','NHIF NMB',]:
        if consultant_category in ['Specialist Consultation','Specialist/Super specialist',]:
            charge_item = 'Specialist Consultation Fee for Fasttrack'
            return charge_item
        if consultant_category == 'Super Specialist Consultation':
            charge_item = 'Super Specialist Consultation Fee for Fasttrack'
            return charge_item
        if consultant_category in ['General Practitioner Consultation','General Practitioner Consultation(Dental)']:
            charge_item = 'General Practitioner Consultation Fee for Fasttrack'
            return charge_item
    charge_item = consultant_category
    return charge_item


@frappe.whitelist()
def create_vital(appointment):
    appointment_doc = frappe.get_doc("Patient Appointment", appointment)
    make_vital(appointment_doc, "patient_appointment")
    appointment_doc.save()
    appointment_doc.reload()


def make_vital(appointment_doc, method):
    if (
        appointment_doc.insurance_subscription
        and not appointment_doc.authorization_number
    ):
        frappe.msgprint(
            _(
                "Authorization number not set to proceed to create vitals for this appointment. Please get the authorization number first and then try again."
            ),
            alert=True,
        )
        return
    if appointment_doc.insurance_subscription and appointment_doc.billing_item:
        appointment_doc.paid_amount, discount_percent = get_insurance_amount(
            appointment_doc.insurance_subscription,
            appointment_doc.billing_item,
            appointment_doc.company,
            appointment_doc.insurance_company,
            appointment_doc.has_no_consultation_charges,
        )
        if discount_percent > 0:
            appointment_doc.hms_tz_is_discount_applied = 1
            frappe.msgprint(
                "Discount of {0} is applied to this Patient: {1}".format(
                    frappe.bold(discount_percent), frappe.bold(appointment_doc.patient)
                ),
                alert=True,
            )

    #set_follow_up(appointment_doc, "invoice_appointment")
    appointment_doc.has_no_consultation_charges = frappe.get_cached_value(
            "Appointment Type",
            appointment_doc.appointment_type,
            "has_no_consultation_charges",
        )
    # SHM Rock: 202
    if appointment_doc.has_no_consultation_charges and appointment_doc.appointment_type:
        if appointment_doc.paid_amount > 0:
                appointment_doc.paid_amount = 0
                frappe.msgprint(
                    _(
                        f"This appointment type: <b>{appointment_doc.appointment_type}</b> has no consultation charges."
                        ),
                        alert=True,
                        )
    if (not appointment_doc.ref_vital_signs) and (
        appointment_doc.invoiced
        or (
            appointment_doc.insurance_subscription
            and appointment_doc.authorization_number
        )
        or method == "patient_appointment"
    ):
        vital_doc = frappe.get_doc(
            dict(
                doctype="Vital Signs",
                patient=appointment_doc.patient,
                appointment=appointment_doc.name,
                company=appointment_doc.company,
            )
        )
        vital_doc.save(ignore_permissions=True)
        appointment_doc.ref_vital_signs = vital_doc.name
        appointment_doc.db_update()
        frappe.msgprint(_("Vital Signs {0} created".format(vital_doc.name)))


def make_encounter(doc, method):
    if doc.is_new():
        return
    if doc.doctype == "Vital Signs":
        if not doc.appointment or doc.inpatient_record:
            return
        if (
            frappe.get_value("Patient Appointment", doc.appointment, "status")
           in ("Cancelled","Sales Invoice Returned")
        ):
            frappe.throw("<b>Appointment is already cancelled</b>")
        source_name = doc.appointment
    elif doc.doctype == "Patient Appointment":
        if (
            (not doc.authorization_number and not doc.mode_of_payment)
            or doc.ref_patient_encounter
            or doc.status in ("Cancelled","Sales Invoice Returned")
        ):
            frappe.msgprint(
            _(
                "Authorization number / Payment / Already created Encounter not set to proceed to create Encounter for this appointment. Please get the authorization number first and then try again."
            ),
            alert=True,
        )
            return

        if doc.insurance_subscription and doc.billing_item and doc.paid_amount <= 0 and not doc.has_no_consultation_charges and not doc.follow_up:
            doc.paid_amount, discount_percent = get_insurance_amount(
                doc.insurance_subscription,
                doc.billing_item,
                doc.company,
                doc.insurance_company,
                doc.has_no_consultation_charges,
            )
            if discount_percent > 0:
                doc.hms_tz_is_discount_applied = 1

        source_name = doc.name

    target_doc = None
    encounter_doc = get_mapped_doc(
        "Patient Appointment",
        source_name,
        {
            "Patient Appointment": {
                "doctype": "Patient Encounter",
                "field_map": [
                    ["appointment", "name"],
                    ["patient", "patient"],
                    ["practitioner", "practitioner"],
                    ["medical_department", "department"],
                    ["patient_sex", "patient_sex"],
                    ["invoiced", "invoiced"],
                    ["company", "company"],
                    ["appointment_type", "appointment_type"],
                ],
            }
        },
        target_doc,
        ignore_permissions=True,
    )
    encounter_doc.encounter_category = "Appointment"

    encounter_doc.save(ignore_permissions=True)
    frappe.msgprint(_("Patient Encounter {0} created".format(encounter_doc.name)))

    if doc.doctype == "Patient Appointment":
        doc.ref_patient_encounter = encounter_doc.name
        doc.db_update()

        if doc.healthcare_package_order:
            return encounter_doc.name


@frappe.whitelist()
def get_authorization_num(
    insurance_subscription,
    company,
    appointment_type,
    card_no,
    referral_no="",
    remarks="",
):
    enable_nhif_api, nhifservice_url = frappe.get_cached_value(
        "Company NHIF Settings", company, ["enable", "nhifservice_url"]
    )
    if not enable_nhif_api:
        frappe.msgprint(
            _("Company {0} not enabled for NHIF Integration".format(company))
        )
        return

    if not card_no:
        frappe.msgprint(
            _(
                "Please set Card No in Healthcare Insurance Subscription {0}".format(
                    insurance_subscription
                )
            )
        )
        return
    card_no = "CardNo=" + str(card_no)
    visit_type_id = (
        "&VisitTypeID="
        + frappe.get_cached_value(
            "Appointment Type", appointment_type, "visit_type_id"
        )[:1]
    )
    referral_no = "&ReferralNo=" + str(referral_no)
    remarks = "&Remarks=" + str(remarks)

    token = get_nhifservice_token(company)

    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token}
    url = (
        str(nhifservice_url)
        + "/nhifservice/breeze/verification/AuthorizeCard?"
        + card_no
        + visit_type_id
        + referral_no
        + remarks
    )

    r = requests.get(url, headers=headers, timeout=30)
    r.raise_for_status()
    frappe.logger().debug({"webhook_success": r.text})
    if json.loads(r.text):
        add_log(
            request_type="AuthorizeCard",
            request_url=url,
            request_header=headers,
            response_data=json.loads(r.text),
            status_code=r.status_code,
        )
        card = json.loads(r.text)
        # console(card)
        if card.get("AuthorizationStatus") != "ACCEPTED":
            frappe.throw(title=card.get("AuthorizationStatus"), msg=card["Remarks"])
        frappe.msgprint(_(card["Remarks"]), alert=True)
        add_scheme(card.get("SchemeID"), card.get("SchemeName"))
        add_product(company, card.get("ProductCode"), card.get("ProductName"))
        update_insurance_subscription(insurance_subscription, card, company)
        return card
    else:
        add_log(
            request_type="AuthorizeCard",
            request_url=url,
            request_header=headers,
            status_code=r.status_code,
        )
        frappe.throw(json.loads(r.text))


def update_insurance_subscription(insurance_subscription, card, company):
    subscription_doc = frappe.get_cached_doc(
        "Healthcare Insurance Subscription", insurance_subscription
    )

    if (
        subscription_doc.hms_tz_product_code != card["ProductCode"]
        or subscription_doc.hms_tz_scheme_id != card["SchemeID"]
    ):
        from hmis.nhif.api.patient import get_coverage_plan

        coverage_plan = get_coverage_plan(card, company)

        if coverage_plan:
            card["CoveragePlanName"] = coverage_plan
            plan_doc = frappe.get_cached_doc(
                "Healthcare Insurance Coverage Plan", coverage_plan
            )

            if plan_doc:
                subscription_doc.insurance_company = plan_doc.insurance_company
                subscription_doc.healthcare_insurance_coverage_plan = plan_doc.name
                subscription_doc.coverage_plan_name = plan_doc.coverage_plan_name

        subscription_doc.hms_tz_product_code = card["ProductCode"]
        subscription_doc.hms_tz_product_name = card["ProductName"]

        subscription_doc.hms_tz_scheme_id = card["SchemeID"]
        subscription_doc.hms_tz_scheme_name = card["SchemeName"]

        subscription_doc.save(ignore_permissions=True)

    return card


@frappe.whitelist()
def send_vfd(invoice_name):
    if "vfd_tz" not in frappe.get_installed_apps():
        frappe.msgprint(_("VFD App Not installed"), alert=True)
        msg = {"enqueue": False}
        return msg
    else:
        from vfd_tz.vfd_tz.api.sales_invoice import enqueue_posting_vfd_invoice

        enqueue_posting_vfd_invoice(invoice_name)
        pos_profile_name = frappe.get_value(
            "Sales Invoice", invoice_name, "pos_profile"
        )
        pos_profile = frappe.get_cached_doc("POS Profile", pos_profile_name)
        msg = {"enqueue": True, "pos_rofile": pos_profile}
        return msg


@frappe.whitelist()
def get_previous_appointment(patient, filters=None):
    the_filters = {"patient": patient, "follow_up": 0, "has_no_consultation_charges":0}
    if filters:
        # when the function is called from frontend
        if type(filters) == str:
            filters = json.loads(filters)
        the_filters.update(filters)
    appointments = frappe.get_all(
        "Patient Appointment",
        filters=the_filters,
        fields=["appointment_date", "practitioner_name", "name"],
        order_by="appointment_date desc",
    )
    if len(appointments):
        return appointments[0]

def set_follow_up(appointment_doc, method):
    validity = manage_fee_validity(appointment_doc)
    if validity:
        appointment_doc.fee_validity = validity.name
        if len(validity.ref_appointments) == 1 and validity.ref_appointments[0].appointment == appointment_doc.name and validity.ref_appointments[0].status == 'Active':
            appointment_doc.follow_up = 0
            frappe.msgprint(
                "This appointment has no valid fee validity for free follow-up.<br>"
                f"Appointment: <b>{appointment_doc.name}</b><br>"
                f"Fee Validity: <b>{validity.name}</b>"
            )
            return "This have valid no fee validity"
        elif len(validity.ref_appointments) == 1 and validity.ref_appointments[0].status == 'Active':
            appointment_doc.follow_up = 1
            appointment_doc.invoiced = 1
            appointment_doc.paid_amount = 0
            frappe.msgprint(_("This appointment has valid fee validity for free follow-up.<br>"
                f"Appointment: <b>{appointment_doc.name}</b><br>"
                f"Follow up set as : <b>{appointment_doc.follow_up}</b><br>"
                f"Fee Validity: <b>{validity.name}</b>")
            )
            return "This have valid fee validity"
        elif len(validity.ref_appointments) > 1:
            filters = {
            "appointment": ["!=", appointment_doc.name],  # This is now valid
            "status": "Active",
            "parent": validity.name
        }
            if frappe.db.exists("Fee Validity Reference", filters):
                appointment_doc.follow_up = 1
                appointment_doc.invoiced = 1
                appointment_doc.paid_amount = 0
                frappe.msgprint("This appointment has a valid fee validity for free follow-up.",validity.name)
                return
    else:
        appointment_doc.follow_up = 0
        #fee_validity = create_fee_validity(appointment_doc)
        #appointment_doc.fee_validity = fee_validity.name
        frappe.msgprint("This appointment has no valid fee validity for free follow-up.")
        return
    

def make_next_doc(doc, method, from_hook=True):
    validate_insurance_subscription(doc)
    check_multiple_appointments(doc)
    if doc.is_new():
        return
    if doc.insurance_subscription:
        is_active, his_patient, coverage_plan = frappe.get_cached_value(
            "Healthcare Insurance Subscription",
            doc.insurance_subscription,
            ["is_active", "patient", "healthcare_insurance_coverage_plan"],
        )
        if not is_active:
            frappe.throw(
                _(
                    "The Insurance Subscription is NOT ACTIVE. Please select the correct Insurance Subscription."
                )
            )

        if doc.patient != his_patient:
            frappe.throw(
                _(
                    "Insurance Subscription belongs to another patient. Please select the correct Insurance Subscription."
                )
            )
        if "NHIF" not in doc.insurance_company and not doc.daily_limit:
            doc.daily_limit = frappe.get_cached_value(
                "Healthcare Insurance Coverage Plan", coverage_plan, "daily_limit"
            )
        if "NHIF" in doc.insurance_company and not doc.authorization_number:
            frappe.throw(
                _(
                    "Please ask the Authorisation."
                )
            )
    if not doc.billing_item:
        doc.billing_item = get_consulting_charge_item(
            doc.appointment_type, doc.practitioner,doc.coverage_plan_name,doc.insurance_company,doc.inpatient_record
        )
        if not doc.billing_item:
            frappe.throw(
                _(
                    "Billing item was not set from {0} for appointment type {1}.".format(
                        doc.practitioner, doc.appointment_type
                    )
                )
            )
        else:
            frappe.msgprint(
                _(
                    "Billing item was set from {0} for appointment type {1}.".format(
                        doc.practitioner, doc.appointment_type
                        )
                        )
                        )
    if from_hook:
        #set_follow_up(doc, method)
        if doc.mode_of_payment:
            doc.has_no_consultation_charges = 1  if doc.appointment_type in ["Health Checkup","Dialysis","Chemotherapy","Physiotherapy"] else 0
        else:
            doc.has_no_consultation_charges = frappe.get_cached_value(
            "Appointment Type",
            doc.appointment_type,
            "has_no_consultation_charges",
        )
    # SHM Rock: 202
    if not doc.patient_age:
        doc.patient_age = calculate_patient_age(doc.patient)
    # fix: followup appointments still require authorization number
    if doc.insurance_subscription and not doc.authorization_number:
        return
    # do not create vital sign or encounter if appointment is already cancelled
    if doc.status in ("Cancelled","Sales Invoice Returned"):
        frappe.msgprint('Message: Appointment already cancelled')
        return
    if doc.appointment_type:
        if doc.has_no_consultation_charges or doc.follow_up:
            if doc.paid_amount > 0:
                    doc.paid_amount = 0
                    frappe.msgprint(
                    _(
                        f"This appointment type: <b>{doc.appointment_type}</b> has no consultation charges."
                    ),
                    alert=True,
                    )
                    make_encounter(doc, method)
                    return
    # do not create vital sign or encounter if appointment is already invoiced
    if doc.mode_of_payment and not doc.ref_sales_invoice and not doc.follow_up:
        return
    if frappe.get_cached_value(
        "Healthcare Practitioner", doc.practitioner, "bypass_vitals"
    ):
        doc.invoiced = 1
        make_encounter(doc, method)
        frappe.msgprint('Message: Vitals bypassed for this appointment')
        return
    else:
        make_vital(doc, method)


@frappe.whitelist()
def validate_insurance_company(insurance_company: str) -> str:
    if frappe.get_value("Healthcare Insurance Company", insurance_company, "disabled"):
        frappe.msgprint(
            _(
                "<b>Insurance Company: <strong>{0}</strong> is disabled, Please choose different insurance subscription</b>".format(
                    insurance_company
                )
            )
        )
        return True
    return False


@frappe.whitelist()
def validate_insurance_subscription(doc):
    if not doc.insurance_subscription:
        return

    if (
        frappe.db.get_value(
            "Healthcare Insurance Subscription", doc.insurance_subscription, "docstatus"
        )
        == 0
    ):
        url = frappe.utils.get_link_to_form(
            "Healthcare Insurance Subscription", doc.insurance_subscription
        )
        frappe.throw(
            _(
                f"Insurance Subscription: <strong>{doc.insurance_subscription}</strong> is on Draft<br>\
                Click here: <strong>{url}</strong> to submit Insurance Subscription"
            )
        )


def calculate_patient_age(patient):
    dob = frappe.get_value("Patient", patient, "dob")
    if not dob:
        frappe.msgprint(
            "<h4 style='background-color: LightCoral'>Please update date of birth for this patient</h4>"
        )
        return None
    diff = date_diff(nowdate(), dob)
    years = diff // 365
    months = (diff - (years * 365)) // 30
    return f"{years} Year(s) {months} Month(s)"


def get_discount_percent(insurance_company):
    """Get discount percent (%) from Non NHIF Insurance Company"""

    discount_percent = 0
    has_price_discount, discount = frappe.get_cached_value(
        "Healthcare Insurance Company",
        insurance_company,
        ["hms_tz_has_price_discount", "hms_tz_price_discount"],
    )
    if has_price_discount and discount == 0:
        frappe.throw(
            _(
                "Please set discount(%) for this insurance company: {0}".format(
                    frappe.bold(insurance_company)
                )
            )
        )

    if has_price_discount and discount > 0:
        discount_percent = discount

    return discount_percent


@frappe.whitelist()
def check_multiple_appointments(doc):
    if doc.healthcare_package_order:
        return
    #if not frappe.db.get_value("Appointment Type", doc.appointment_type,"has_no_consultation_charges"):
    filters={
            "patient": doc.patient,
            "coverage_plan_card_number": doc.coverage_plan_card_number,
            "appointment_date": frappe.utils.nowdate(),
            "status": ["not in", ["Cancelled","Sales Invoice Returned"]],
            "name": ["!=", doc.name],
            }
    if doc.insurance_company:
        filters["nhif_patient_claim"] = ["is", "not set"]
        if doc.insurance_company in ("NHIF","NHIF Town","NHIF Upanga - RSPDC") or doc.department == 'General':
            filters["department"] = doc.department
        else:
            filters["practitioner"] = doc.practitioner
    if doc.mode_of_payment:
        if doc.department == 'General':
            filters["department"] = doc.department
            filters["status"] = "Open"
        else:
            filters["practitioner"] = doc.practitioner

    
    appointments = frappe.get_list(
        "Patient Appointment",
        filters=filters,
        fields=["name", "department", "practitioner","appointment_date"],
        order_by = 'appointment_date desc',
    )

    if len(appointments) > 0:
        msg = f"Patient already has an appointment: <b>{appointments[0].name}</b> with Practitioner: <b>{appointments[0].practitioner}</b>. \
            <br>It is advised to have only one appointment per day for : <b>{appointments[0].appointemnt_date}<b>."
        frappe.throw(msg)
        frappe.msgprint(
            msg,
            alert=True,
        )
