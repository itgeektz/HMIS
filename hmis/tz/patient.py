"""Tanzania pack: patient helpers from hms_tz's Patient (customer without default price list, patient details
for NHIF forms). Adapted from hms_tz (Aakvatech, MIT; see NOTICE.md)."""
# -*- coding: utf-8 -*-
# Copyright (c) 2015, ESS LLP and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, cstr, getdate, flt
import dateutil
from frappe.contacts.address_and_contact import (
    load_address_and_contact,
    delete_contact_and_address,
)
from frappe.model.naming import set_name_by_naming_series
from frappe.utils.nestedset import get_root_of
from erpnext import get_default_currency
from hmis.healthcare.doctype.healthcare_settings.healthcare_settings import (
    get_receivable_account,
    get_income_account,
    send_registration_sms,
)




def create_customer(doc):
    customer = frappe.get_doc(
        {
            "doctype": "Customer",
            "customer_name": doc.patient_name,
            "customer_group": doc.customer_group
            or frappe.db.get_single_value("Selling Settings", "customer_group"),
            "territory": doc.territory
            or frappe.db.get_single_value("Selling Settings", "territory"),
            "customer_type": "Individual",
            "default_currency": doc.default_currency,
            # 'default_price_list': doc.default_price_list,
            "language": doc.language,
        }
    ).insert(ignore_permissions=True, ignore_mandatory=True)

    frappe.db.set_value("Patient", doc.name, "customer", customer.name)
    frappe.msgprint(_("Customer {0} is created.").format(customer.name), alert=True)


@frappe.whitelist()
def get_patient_detail(patient):
    patient_dict = frappe.db.sql(
        """select * from tabPatient where name=%s""", (patient), as_dict=1
    )
    if not patient_dict:
        frappe.throw(_("Patient not found"))
    vital_sign = frappe.db.sql(
        """select * from `tabVital Signs` where patient=%s
		order by signs_date desc limit 1""",
        (patient),
        as_dict=1,
    )

    details = patient_dict[0]
    if vital_sign:
        details.update(vital_sign[0])
    return details
