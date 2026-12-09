"""Cut-over from separate healthcare / hms_tz / regency apps to the copies inside HMIS.

The doctypes keep their names and modules, so the data stays where it is. What has to move is
the bookkeeping: which app owns each module, and which patches already ran.
"""

import frappe

# app that used to own the code -> (modules it owned, its patch prefix -> the HMIS prefix)
ABSORBED = {
	"healthcare": (("Healthcare",), {"healthcare.patches.": "hmis.healthcare.patches."}),
	"hms_tz": (("Hms Tz", "NHIF"), {"hms_tz.patches.": "hmis.hms_tz.patches."}),
	"regency": (("Regency",), {"regency.patches.": "hmis.regency.patches."}),
}
# a site that ran these apps gets the matching HMIS switch turned on
SWITCHES = {
	"hms_tz": ["tanzania_pack", "auto_cancel_stale_appointments", "guard_appointment_cancellation", "block_discharge_unbilled",
		"masters_disable_not_delete", ("discharge_pending_orders", "Block")],
	"regency": ["regency_workflow"],
}


def _installed():
	return frappe.get_installed_apps()


def before_migrate():
	apps = _installed()
	still = [a for a in ABSORBED if a in apps]
	if still:
		installed = [a for a in apps if a not in still]
		frappe.db.set_global("installed_apps", frappe.as_json(installed))
		pending = [f for a in still for f in SWITCHES.get(a, [])]
		if pending:
			frappe.db.set_global("hmis_switches_after_absorb", frappe.as_json(pending))
		if frappe.db.table_exists("Installed Application"):
			frappe.db.delete("Installed Application", {"app_name": ["in", still]})
		frappe.db.commit()
		frappe.clear_cache()
		frappe.throw(
			"HMIS now contains {0}. They were removed from this site's installed apps (no data was deleted). "
			"Remove them from the bench (or leave them unused) and run `bench migrate` again.".format(", ".join(still)),
			title="Run migrate again",
		)
	for app, (modules, prefixes) in ABSORBED.items():
		for m in modules:
			if frappe.db.exists("Module Def", m) and frappe.db.get_value("Module Def", m, "app_name") != "hmis":
				frappe.db.set_value("Module Def", m, "app_name", "hmis", update_modified=False)
		for old, new in prefixes.items():
			for row in frappe.get_all("Patch Log", filters={"patch": ["like", old + "%"]}, pluck="patch"):
				moved = new + row[len(old):]
				if not frappe.db.exists("Patch Log", {"patch": moved}):
					frappe.get_doc({"doctype": "Patch Log", "patch": moved}).db_insert()
	frappe.db.commit()


def apply_switches():
	"""after_migrate: turn on the HMIS switches for apps this site used to run (schema is synced by now)."""
	pending = frappe.db.get_global("hmis_switches_after_absorb")
	if not pending:
		return
	meta = frappe.get_meta("HMIS Settings")
	for item in frappe.parse_json(pending):
		field, value = (item[0], item[1]) if isinstance(item, list) else (item, 1)
		if meta.has_field(field):
			frappe.db.set_single_value("HMIS Settings", field, value)
	frappe.db.set_global("hmis_switches_after_absorb", None)
	frappe.db.commit()
