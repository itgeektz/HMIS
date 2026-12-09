"""Run Tanzania pack (hms_tz) handlers only where the pack applies.

Each hms_tz handler gets a small wrapper here. Frappe resolves hooks by dotted path, so the wrappers
are real module attributes, named from a hash of the handler path (see ``name_for``).
"""

import hashlib

import frappe


def name_for(path):
	return "h_" + hashlib.md5(path.encode()).hexdigest()[:12]


def pack_on():
	try:
		return bool(frappe.db.get_single_value("HMIS Settings", "tanzania_pack"))
	except Exception:
		return False


def applies(doc=None):
	if not pack_on():
		return False
	company = doc.get("company") if doc is not None and hasattr(doc, "get") else None
	if not company:
		return True
	return frappe.get_cached_value("Company", company, "country") == "Tanzania"


def regency_on():
	try:
		return bool(frappe.db.get_single_value("HMIS Settings", "regency_workflow"))
	except Exception:
		return False


def _make(path, takes_doc):
	check = regency_on if path.startswith("hmis.regency.") else None

	def wrapper(*args, **kwargs):
		doc = args[0] if (takes_doc and args) else None
		if not (check() if check else applies(doc)):
			return None
		return frappe.get_attr(path)(*args, **kwargs)

	wrapper.__name__ = name_for(path)
	wrapper.__doc__ = f"Tanzania pack: {path}"
	return wrapper


def handler_paths():
	from hmis.tz import pack

	out = {}
	for events in pack.DOC_EVENTS.values():
		for path in events.values():
			for p in [path] if isinstance(path, str) else path:
				out[p] = True
	for events in list(pack.REGENCY_DOC_EVENTS.values()) + list(pack.TZ_EXTRA_DOC_EVENTS.values()):
		for path in events.values():
			out[path] = True
	sched = pack.SCHEDULER_EVENTS
	for k, v in sched.items():
		for p in (v if k != "cron" else [x for xs in v.values() for x in xs]):
			out[p] = False
	return out


for _p, _takes_doc in handler_paths().items():
	globals()[name_for(_p)] = _make(_p, _takes_doc)


def boot_session(bootinfo):
	bootinfo.hmis_tanzania = pack_on()
