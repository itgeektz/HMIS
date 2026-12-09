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


def _route_modules_to_hmis():
	"""While the old apps are still on the bench, Frappe may map their module names to them; HMIS owns them now."""
	from frappe import scrub

	frappe.setup_module_map()
	changed = False
	for _app, (modules, _p) in ABSORBED.items():
		for m in modules:
			if frappe.local.module_app.get(scrub(m)) != "hmis":
				frappe.local.module_app[scrub(m)] = "hmis"
				changed = True
	if changed:
		frappe.cache().set_value("module_app", frappe.local.module_app)


def _drop_old_apps(still):
	installed = [a for a in _installed() if a not in still]
	frappe.db.set_global("installed_apps", frappe.as_json(installed))
	if frappe.db.table_exists("Installed Application"):
		frappe.db.delete("Installed Application", {"app_name": ["in", still]})
	pending = [f for a in still for f in SWITCHES.get(a, [])]
	if pending:
		frappe.db.set_global("hmis_switches_after_absorb", frappe.as_json(pending))


def _carry_bookkeeping():
	for _app, (modules, prefixes) in ABSORBED.items():
		for m in modules:
			if frappe.db.exists("Module Def", m) and frappe.db.get_value("Module Def", m, "app_name") != "hmis":
				frappe.db.set_value("Module Def", m, "app_name", "hmis", update_modified=False)
		for old, new in prefixes.items():
			for row in frappe.get_all("Patch Log", filters={"patch": ["like", old + "%"]}, pluck="patch"):
				moved = new + row[len(old):]
				if not frappe.db.exists("Patch Log", {"patch": moved}):
					frappe.get_doc({"doctype": "Patch Log", "patch": moved}).db_insert()


def _absorbed_patches(kind):
	"""HMIS patches carried from the old apps (e.g. hmis.healthcare.patches.*) of one kind."""
	from frappe.modules.patch_handler import PatchType, get_patches_from_app

	prefixes = [new for _a, (_m, pre) in ABSORBED.items() for new in pre.values()]
	return [p for p in get_patches_from_app("hmis", getattr(PatchType, kind)) if any(p.startswith(x) for x in prefixes)]


RENAMES = ("rename_", "medical_code_from_field")  # must run before HMIS syncs its doctypes


def _run_pending(kind, only_renames=False):
	"""Run old-app data patches this site never ran (under the old or the new name)."""
	from frappe.modules.patch_handler import execute_patch

	done = []
	for patch in _absorbed_patches(kind):
		if only_renames and not any(r in patch for r in RENAMES):
			continue
		if frappe.db.exists("Patch Log", {"patch": patch}):
			continue
		execute_patch(patch)
		done.append(patch)
	return done


def before_install():
	"""install-app hmis on a site that runs healthcare / hms_tz / regency (without HMIS yet).

	The old apps are taken off the site (their tables and data stay), their patch history is carried
	over, and their data patches that never ran here are applied before HMIS syncs the doctypes
	(for example Healthcare v15 renaming Medical Code to Code Value). The rest run after install."""
	still = [a for a in ABSORBED if a in _installed()]
	if not still:
		return
	_route_modules_to_hmis()
	_drop_old_apps(still)
	_carry_bookkeeping()
	frappe.db.commit()
	ran = _run_pending("pre_model_sync", only_renames=True)
	# the installer re-creates the module records of HMIS; the old apps' ones (or ones re-made by the
	# rename patches) would clash
	for app in still:
		for m in ABSORBED[app][0]:
			frappe.db.delete("Module Def", {"name": m})
	frappe.db.set_global("hmis_adopting", frappe.as_json({"apps": still, "pre": ran}))
	frappe.db.commit()


def after_install():
	"""Second half of before_install: post-sync data patches the site never ran under the old apps."""
	state = frappe.db.get_global("hmis_adopting")
	if not state:
		return
	state = frappe.parse_json(state)
	_route_modules_to_hmis()
	logged = set(frappe.get_all("Patch Log", filters={"patch": ["like", "hmis.healthcare.patches.%"]}, pluck="patch"))
	old_logged = {"hmis.healthcare.patches." + p[len("healthcare.patches."):] for p in frappe.get_all("Patch Log",
		filters={"patch": ["like", "healthcare.patches.%"]}, pluck="patch")}
	from frappe.modules.patch_handler import execute_patch

	ran = []
	for patch in _absorbed_patches("pre_model_sync") + _absorbed_patches("post_model_sync"):
		if patch in old_logged or patch in state.get("pre", []):
			continue
		if patch in logged:  # marked done by the installer, but this site never ran it under the old app
			frappe.db.delete("Patch Log", {"patch": patch})
		execute_patch(patch)
		ran.append(patch)
	_carry_bookkeeping()
	apply_switches()
	from hmis.tz.setup import after_migrate as tz_fields

	tz_fields()  # a former hms_tz site: install the hms_tz fields and property setters now
	frappe.db.set_global("hmis_adopting", None)
	frappe.db.commit()
	return ran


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
