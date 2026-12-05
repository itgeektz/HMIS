import frappe

no_cache = 1


def get_context(context):
	sp_name = frappe.form_dict.get("sp")
	context.no_cache = 1
	context.show_sidebar = False
	context.title = frappe._("Check in")
	context.sp = None
	if sp_name and frappe.db.exists("HMIS Service Point", sp_name):
		sp = frappe.db.get_value(
			"HMIS Service Point",
			sp_name,
			["name", "service_point_name", "company", "allow_remote_tokens", "enabled", "latitude", "longitude"],
			as_dict=True,
		)
		if sp.enabled:
			context.sp = {
				"name": sp.name,
				"label": sp.service_point_name,
				"company": sp.company,
				"allow_remote": bool(sp.allow_remote_tokens),
				"has_geo": bool(sp.latitude or sp.longitude),
			}
	context.qr = frappe.form_dict.get("q") or ""
	return context
