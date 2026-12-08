"""Cut-over from separate healthcare / hms_tz / regency apps to the copies inside HMIS.

The doctypes keep their names and modules, so the data stays where it is. What has to move is
the bookkeeping: which app owns each module, and which patches already ran.
"""

import frappe

# app that used to own the code -> (modules it owned, its patch prefix -> the HMIS prefix)
ABSORBED = {
	"healthcare": (("Healthcare",), {"healthcare.patches.": "hmis.healthcare.patches."}),
}


def _installed():
	return frappe.get_installed_apps()


def before_migrate():
	apps = _installed()
	still = [a for a in ABSORBED if a in apps]
	if still:
		installed = [a for a in apps if a not in still]
		frappe.db.set_global("installed_apps", frappe.as_json(installed))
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
