frappe.query_reports["HMIS Collections"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", default: frappe.defaults.get_user_default("Company") },
		{ fieldname: "from_date", label: __("From"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", default: frappe.datetime.get_today() },
		{ fieldname: "cashier", label: __("Cashier"), fieldtype: "Link", options: "User" },
		{ fieldname: "cashier_shift", label: __("Shift"), fieldtype: "Link", options: "HMIS Cashier Shift" },
		{ fieldname: "mode_of_payment", label: __("Mode"), fieldtype: "Link", options: "Mode of Payment" },
	],
};
