"""Tanzania pack: appointment helpers from hms_tz's Patient Appointment (availability by Practitioner
Availability, appointment item for insurance plans). Adapted from hms_tz (Aakvatech, MIT; see NOTICE.md)."""
# -*- coding: utf-8 -*-
# Copyright (c) 2015, ESS LLP and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe.model.document import Document
import json
from frappe.utils import (
    getdate,
    get_time,
    add_days,
    time_diff_in_seconds,
    flt,
    add_to_date,
)
from frappe.model.mapper import get_mapped_doc
from frappe import _
import datetime
from frappe.core.doctype.sms_settings.sms_settings import send_sms
from erpnext.setup.doctype.employee.employee import is_holiday
from hmis.healthcare.doctype.healthcare_settings.healthcare_settings import (
    get_receivable_account,
    get_income_account,
)
from hmis.hms_tz.utils import (
    check_fee_validity,
    get_service_item_and_practitioner_charge,
    manage_fee_validity,
)




@frappe.whitelist()
def check_payment_fields_reqd(patient):
    automate_invoicing = 0
    free_follow_ups = frappe.db.get_single_value(
        "Healthcare Settings", "enable_free_follow_ups"
    )
    if automate_invoicing:
        if free_follow_ups:
            fee_validity = frappe.db.exists(
                "Fee Validity", {"patient": patient, "status": "Pending"}
            )
            if fee_validity:
                return {"fee_validity": fee_validity}
            if check_is_new_patient(patient):
                return False
        return True
    return False


def check_is_new_patient(patient, name=None):
    filters = {"patient": patient, "status": ["not in", ["Cancelled", "Sales Invoice Returned"]]}
    if name:
        filters["name"] = ("!=", name)

    has_previous_appointment = frappe.db.exists("Patient Appointment", filters)
    if has_previous_appointment:
        return False
    return True


def get_appointment_item(appointment_doc, item):
    service_item, practitioner_charge = get_service_item_and_practitioner_charge(
        appointment_doc
    )
    item.item_code = service_item
    item.description = _("Consulting Charges: {0}").format(appointment_doc.practitioner)
    item.income_account = get_income_account(
        appointment_doc.practitioner, appointment_doc.company
    )
    item.cost_center = frappe.get_cached_value(
        "Company", appointment_doc.company, "cost_center"
    )
    item.rate = practitioner_charge
    item.amount = practitioner_charge
    item.qty = 1
    item.reference_dt = "Patient Appointment"
    item.reference_dn = appointment_doc.name
    return item


@frappe.whitelist()
def get_availability_data(date, practitioner):
    """
    Get availability data of 'practitioner' on 'date'
    :param date: Date to check in schedule
    :param practitioner: Name of the practitioner
    :return: dict containing a list of available slots, list of appointments and time of appointments
    """

    date = getdate(date)
    weekday = date.strftime("%A")

    practitioner_doc = frappe.get_doc("Healthcare Practitioner", practitioner)

    check_employee_wise_availability(date, practitioner_doc)
    present_events = get_present_event(practitioner, date)

    if practitioner_doc.practitioner_schedules or present_events:
        slot_details = get_available_slots(practitioner_doc, date)
        present_events = get_present_event_slots(present_events, date, practitioner)
    else:
        frappe.throw(
            _(
                "{0} does not have a Healthcare Practitioner Schedule. Add it in Healthcare Practitioner master"
            ).format(practitioner),
            title=_("Practitioner Schedule Not Found"),
        )

    if not slot_details and not present_events:
        # TODO: return available slots in nearby dates
        frappe.throw(
            _("Healthcare Practitioner not available on {0}").format(weekday),
            title=_("Not Available"),
        )

    return {"slot_details": slot_details, "present_events": present_events}


def check_employee_wise_availability(date, practitioner_doc):
    employee = None
    if practitioner_doc.employee:
        employee = practitioner_doc.employee
    elif practitioner_doc.user_id:
        employee = frappe.db.get_value(
            "Employee", {"user_id": practitioner_doc.user_id}, "name"
        )

    if employee:
        # check holiday
        if is_holiday(employee, date):
            frappe.throw(_("{0} is a holiday".format(date)), title=_("Not Available"))

        # check leave status
        leave_record = frappe.db.sql(
            """select half_day from `tabLeave Application`
			where employee = %s and %s between from_date and to_date
			and docstatus = 1""",
            (employee, date),
            as_dict=True,
        )
        if leave_record:
            if leave_record[0].half_day:
                frappe.throw(
                    _("{0} is on a Half day Leave on {1}").format(
                        practitioner_doc.name, date
                    ),
                    title=_("Not Available"),
                )
            else:
                frappe.throw(
                    _("{0} is on Leave on {1}").format(practitioner_doc.name, date),
                    title=_("Not Available"),
                )


def get_present_event(practitioner, date):
    present_events = frappe.db.sql(
        """
		select
			name, availability, from_time, to_time, from_date, to_date, duration, service_unit, repeat_this_event, repeat_on, repeat_till,
			monday, tuesday, wednesday, thursday, friday, saturday, sunday
		from
			`tabPractitioner Availability`
		where
			practitioner = %(practitioner)s and present = 1 and
			(
				(repeat_this_event = 1 and (from_date<=%(date)s and ifnull(repeat_till, "3000-01-01")>=%(date)s))
				or
				(repeat_this_event != 1 and (from_date<=%(date)s and to_date>=%(date)s))
			)
		order by
			from_date, from_time
	""".format(),
        {"practitioner": practitioner, "date": getdate(date)},
        as_dict=True,
    )
    return present_events if present_events else ""


def get_absent_event(practitioner, date):
    # Absent events
    absent_events = frappe.db.sql(
        """
		select
			name, availability, from_time, to_time, from_date, to_date, duration, service_unit, service_unit, repeat_this_event, repeat_on, repeat_till,
			monday, tuesday, wednesday, thursday, friday, saturday, sunday
		from
			`tabPractitioner Availability`
		where
			practitioner = %(practitioner)s and present != 1 and
			(
				(repeat_this_event = 1 and (from_date<=%(date)s and ifnull(repeat_till, "3000-01-01")>=%(date)s))
				or
				(repeat_this_event != 1 and (from_date<=%(date)s and to_date>=%(date)s))
			)
	""".format(),
        {"practitioner": practitioner, "date": getdate(date)},
        as_dict=True,
    )

    if absent_events:
        remove_events, add_events = remove_events_by_repeat_on(absent_events, date)
        for e in remove_events:
            absent_events.remove(e)
        absent_events = absent_events + add_events
    return absent_events if absent_events else []


def get_available_slots(practitioner_doc, date):
    available_slots = []
    slot_details = []
    weekday = date.strftime("%A")
    practitioner = practitioner_doc.name

    for schedule_entry in practitioner_doc.practitioner_schedules:
        if schedule_entry.schedule:
            practitioner_schedule = frappe.get_doc(
                "Practitioner Schedule", schedule_entry.schedule
            )
        else:
            frappe.throw(
                _(
                    "{0} does not have a Healthcare Practitioner Schedule. Add it in Healthcare Practitioner"
                ).format(frappe.bold(practitioner)),
                title=_("Practitioner Schedule Not Found"),
            )

        if practitioner_schedule:
            available_slots = []
            for time_slot in practitioner_schedule.time_slots:
                if weekday == time_slot.day:
                    available_slots.append(time_slot)

            if available_slots:
                appointments = []
                allow_overlap = 0
                service_unit_capacity = 0
                # fetch all appointments to practitioner by service unit
                filters = {
                    "practitioner": practitioner,
                    "service_unit": schedule_entry.service_unit,
                    "appointment_date": date,
                    "status": ["not in", ["Cancelled","Sales Invoice Returned"]],
                }

                if schedule_entry.service_unit:
                    slot_name = (
                        schedule_entry.schedule + " - " + schedule_entry.service_unit
                    )
                    allow_overlap, service_unit_capacity = frappe.get_value(
                        "Healthcare Service Unit",
                        schedule_entry.service_unit,
                        ["overlap_appointments", "total_service_unit_capacity"],
                    )
                    if not allow_overlap:
                        # fetch all appointments to service unit
                        filters.pop("practitioner")
                else:
                    slot_name = schedule_entry.schedule
                    # fetch all appointments to practitioner without service unit
                    filters["practitioner"] = practitioner
                    filters.pop("service_unit")

                appointments = frappe.get_all(
                    "Patient Appointment",
                    filters=filters,
                    fields=["name", "appointment_time", "duration", "status"],
                )

                absent_events = get_absent_event(practitioner, date)

                slot_details.append(
                    {
                        "slot_name": slot_name,
                        "service_unit": schedule_entry.service_unit,
                        "absent_events": absent_events,
                        "avail_slot": available_slots,
                        "appointments": appointments,
                        "allow_overlap": allow_overlap,
                        "service_unit_capacity": service_unit_capacity,
                    }
                )

    return slot_details


def get_present_event_slots(present_events, date, practitioner):
    present_events_details = []
    if present_events:
        remove_events, add_events = remove_events_by_repeat_on(present_events, date)
        for e in remove_events:
            present_events.remove(e)
        present_events = present_events + add_events

        for present_event in present_events:
            event_available_slots = []
            total_time_diff = (
                time_diff_in_seconds(present_event.to_time, present_event.from_time)
                / 60
            )
            from_time = present_event.from_time
            slot_name = present_event.availability
            for x in range(0, int(total_time_diff), present_event.duration):
                to_time = from_time + datetime.timedelta(
                    seconds=present_event.duration * 60
                )
                event_available_slots.append(
                    {"from_time": from_time, "to_time": to_time}
                )
                from_time = to_time
            appointments = []
            if event_available_slots:
                appointments = []
                allow_overlap = 0
                service_unit_capacity = 0
                # fetch all appointments to practitioner by service unit
                filters = {
                    "practitioner": practitioner,
                    "service_unit": present_event.service_unit,
                    "appointment_date": date,
                    "status": ["not in", ["Cancelled","Sales Invoice Returned"]],
                }

                if present_event.service_unit:
                    slot_name = slot_name + " - " + present_event.service_unit
                    allow_overlap, service_unit_capacity = frappe.get_value(
                        "Healthcare Service Unit",
                        present_event.service_unit,
                        ["overlap_appointments", "total_service_unit_capacity"],
                    )
                    if not allow_overlap:
                        # fetch all appointments to service unit
                        filters.pop("practitioner")
                else:
                    # fetch all appointments to practitioner without service unit
                    filters["practitioner"] = practitioner
                    filters.pop("service_unit")

                appointments = frappe.get_all(
                    "Patient Appointment",
                    filters=filters,
                    fields=["name", "appointment_time", "duration", "status"],
                    order_by="appointment_date, appointment_time",
                )

                absent_events = get_absent_event(practitioner, date)

                present_events_details.append(
                    {
                        "slot_name": slot_name,
                        "service_unit": present_event.service_unit,
                        "availability": present_event.name,
                        "avail_slot": event_available_slots,
                        "appointments": appointments,
                        "absent_events": absent_events,
                        "allow_overlap": allow_overlap,
                        "service_unit_capacity": service_unit_capacity,
                    }
                )
    return present_events_details


def remove_events_by_repeat_on(events_list, date):
    remove_events = []
    add_events = []

    weekdays = [
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ]
    if events_list:
        i = 0
        for event in events_list:
            if event.repeat_this_event:
                if event.repeat_on == "Every Day":
                    if event[weekdays[getdate(date).weekday()]]:
                        add_events.append(event.copy())
                    remove_events.append(event.copy())

                if event.repeat_on == "Every Week":
                    if getdate(event.from_date).weekday() == getdate(date).weekday():
                        add_events.append(event.copy())
                    remove_events.append(event.copy())

                if event.repeat_on == "Every Month":
                    if getdate(event.from_date).day == getdate(date).day:
                        add_events.append(event.copy())
                    remove_events.append(event.copy())

                if event.repeat_on == "Every Year":
                    if getdate(event.from_date).strftime("%j") == getdate(
                        date
                    ).strftime("%j"):
                        add_events.append(event.copy())
                    remove_events.append(event.copy())
    return remove_events, add_events
