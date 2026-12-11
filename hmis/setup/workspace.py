"""The HMIS workspace, built from the code on every install and migrate.

Nothing here lists doctypes one by one: every doctype, page and report of the HMIS modules is found from the
metadata and placed on a card by its module. A new module or doctype therefore appears on the workspace after
the next `bench migrate`; the maps below only choose card names, order and a few moves. Users only see the
links they have permission for. Turn off HMIS Settings > Keep HMIS Workspace in Sync to keep your own edits.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint

WORKSPACE = "HMIS"

# modules HMIS owns (the absorbed apps keep their own workspaces)
OWN_MODULES = ("HMIS Setup", "Patient Flow", "Clinical", "Records Security", "Revenue Cycle", "Workforce", "Operations", "Kenya DHA", "HMIS Inpatient",
	"HMIS Doctor Share", "HMIS Laboratory", "HMIS Emergency", "HMIS Finance")

# card per module, in the order cards are shown; a module not listed gets a card named after it
CARDS = [
	("Front Desk and OPD", ["Patient Flow"]),
	("Emergency", ["HMIS Emergency"]),
	("Inpatient", ["HMIS Inpatient"]),
	("Laboratory", ["HMIS Laboratory"]),
	("Pharmacy", ["Operations"]),
	("Billing and Money", ["HMIS Finance"]),
	("Insurance and Claims", ["Revenue Cycle"]),
	("Kenya DHA and SHA", ["Kenya DHA"]),
	("Doctor Share", ["HMIS Doctor Share"]),
	("Medical Records", ["Records Security", "Clinical"]),
	("Workforce", ["Workforce"]),
	("Setup", ["HMIS Setup"]),
]

# doctypes that belong on another card than their module's
MOVE = {
	"HMIS Emergency Registration": "Emergency",
	"HMIS Deposit": "Billing and Money", "HMIS Advance Rule": "Billing and Money", "HMIS Approval Request": "Billing and Money",
	"HMIS Approver Rule": "Billing and Money",
	"HMIS Claim Batch": "Insurance and Claims", "HMIS Rejection Reason": "Insurance and Claims",
}

# Frappe Health doctypes worth having next to the HMIS ones (shown only when they exist)
EXTRA = {
	"Front Desk and OPD": ["Patient", "Patient Appointment", "Vital Signs", "Patient Encounter", "Healthcare Practitioner"],
	"Inpatient": ["Healthcare Service Unit"],
	"Laboratory": ["Lab Test"],
	"Setup": ["Practitioner Schedule", "Appointment Type", "Healthcare Service Unit Type", "Lab Test Template", "Medical Department"],
}

# words that make a doctype configuration (it goes to '<card> Setup' when a card has three or more) or a log
SETUP_WORDS = ("Rule", "Policy", "Template", "Type", "Reason", "Specimen", "Container", "Analyser", "Collection Point", "External Lab", "Station", "Plan",
	"Contract", "Credential", "Service Point", "Group")
LOG_WORDS = (" Log", " Event", " Outbox", " Version")

# pages shown first as shortcuts, in this order (others follow alphabetically)
PAGE_ORDER = ["opd-desk", "er-board", "bed-board", "nursing-station", "hmis-queue-board", "hmis-patient-emr", "lab-collection", "lab-reception", "lab-tests",
	"lab-outsourced", "doctor-share", "dha-control-centre", "terminology-workbench"]
COLOURS = ["Blue", "Red", "Green", "Cyan", "Purple", "Orange", "Pink", "Yellow", "Grey"]


NOT_SETUP = {"HMIS Patient Policy"}  # patient data, though the name says policy


def _is_setup(name):
	return name not in NOT_SETUP and any(w in name for w in SETUP_WORDS)


def _is_log(name):
	return any(name.endswith(w) or w + " " in name for w in LOG_WORDS)


def _label(name):
	short = name[5:] if name.startswith("HMIS ") else name
	return name if short in ("Settings",) else short


def plan():
	"""{shortcuts: [(label, type, target)], cards: [(card, [(label, type, target, is_query_report)])]} from the metadata."""
	modules = [m for m in OWN_MODULES if frappe.db.exists("Module Def", m)]
	for m in frappe.get_all("Module Def", filters={"app_name": "hmis"}, pluck="name"):
		if m not in modules and m not in ("Healthcare", "Hms Tz", "NHIF", "Regency"):
			modules.append(m)  # a new HMIS module shows up by itself
	card_of_module = {m: card for card, mods in CARDS for m in mods}
	order = [c for c, _m in CARDS]
	cards = {}

	def add(card, entry):
		if card not in cards:
			cards[card] = []
			if card not in order:
				order.append(card)
		if entry not in cards[card]:
			cards[card].append(entry)

	doctypes = frappe.get_all("DocType", filters={"module": ("in", modules), "istable": 0}, fields=["name", "module", "issingle"], order_by="name")
	tz = cint(frappe.db.get_single_value("HMIS Settings", "tanzania_pack")) if frappe.db.exists("DocType", "HMIS Settings") else 0
	if tz:
		doctypes += frappe.get_all("DocType", filters={"module": "NHIF", "istable": 0}, fields=["name", "module", "issingle"], order_by="name")
	singles, logs, setups = [], [], {}
	for d in doctypes:
		if d.issingle:
			singles.append(d.name)
			continue
		if _is_log(d.name):
			logs.append(d.name)
			continue
		card = MOVE.get(d.name) or ("Tanzania NHIF" if d.module == "NHIF" else card_of_module.get(d.module, d.module))
		if _is_setup(d.name):
			setups.setdefault(card, []).append(d.name)
		else:
			add(card, (_label(d.name), "DocType", d.name, 0))
	for card, names in EXTRA.items():
		for n in names:
			if frappe.db.exists("DocType", n):
				add(card, (n, "DocType", n, 0))
	for card, names in setups.items():
		target = f"{card} Setup" if len(names) >= 3 else card
		if target != card and target not in order:
			order.insert(order.index(card) + 1 if card in order else len(order), target)
		for n in names:
			add(target, (_label(n), "DocType", n, 0))
	for n in singles:
		add("Settings", (_label(n), "DocType", n, 0))
	for n in logs:
		add("Logs and Audit", (_label(n), "DocType", n, 0))
	for r in frappe.get_all("Report", filters={"module": ("in", modules), "is_standard": "Yes", "disabled": 0}, fields=["name", "report_type"], order_by="name"):
		add("Reports", (_label(r.name), "Report", r.name, 1 if r.report_type in ("Script Report", "Query Report") else 0))

	pages = frappe.get_all("Page", filters={"module": ("in", modules)}, fields=["name", "title"])
	rank = {p: i for i, p in enumerate(PAGE_ORDER)}
	pages.sort(key=lambda p: (rank.get(p.name, len(rank)), p.title or p.name))
	shortcuts = [(p.title or p.name, "Page", p.name) for p in pages]
	return {"shortcuts": shortcuts, "cards": [(c, cards[c]) for c in order if cards.get(c)]}


def _block(kind, data):
	return {"id": frappe.generate_hash(length=10), "type": kind, "data": data}


def build_doc(p):
	content = [_block("header", {"text": f'<span class="h4"><b>{_("Desks and boards")}</b></span>', "col": 12})]
	content += [_block("shortcut", {"shortcut_name": label, "col": 3}) for label, _t, _n in p["shortcuts"]]
	content.append(_block("spacer", {"col": 12}))
	content.append(_block("header", {"text": f'<span class="h4"><b>{_("Work")}</b></span>', "col": 12}))
	content += [_block("card", {"card_name": card, "col": 4}) for card, _l in p["cards"]]
	links = []
	for card, entries in p["cards"]:
		links.append({"type": "Card Break", "label": card, "link_count": len(entries), "hidden": 0, "onboard": 0})
		for label, kind, target, query in entries:
			links.append({"type": "Link", "label": label, "link_type": kind, "link_to": target, "is_query_report": query, "hidden": 0, "onboard": 0,
				"link_count": 0})
	shortcuts = [{"type": kind, "label": label, "link_to": target, "color": COLOURS[i % len(COLOURS)]} for i, (label, kind, target) in enumerate(p["shortcuts"])]
	return content, links, shortcuts


def sync(force=False):
	"""Create or refresh the HMIS workspace from the code (after_install, after_migrate, or on demand)."""
	if not force and frappe.db.exists("DocType", "HMIS Settings"):
		on = frappe.db.get_single_value("HMIS Settings", "workspace_auto_sync")
		if on is not None and not cint(on) and frappe.db.exists("Workspace", WORKSPACE):
			return None
	p = plan()
	content, links, shortcuts = build_doc(p)
	ws = frappe.get_doc("Workspace", WORKSPACE) if frappe.db.exists("Workspace", WORKSPACE) else frappe.new_doc("Workspace")
	ws.update({"label": WORKSPACE, "title": WORKSPACE, "module": "HMIS Setup", "icon": "healthcare", "public": 1, "is_hidden": 0, "for_user": "",
		"sequence_id": 1, "content": json.dumps(content)})
	if ws.meta.has_field("app"):
		ws.app = "hmis"
	if ws.meta.has_field("type"):
		ws.type = "Workspace"
	ws.set("links", links)
	ws.set("shortcuts", shortcuts)
	ws.set("charts", [])
	ws.set("number_cards", [])
	flag = frappe.flags.in_patch
	frappe.flags.in_patch = True  # build in the database only; never export files into the app
	try:
		ws.flags.ignore_permissions = True
		ws.flags.ignore_links = True
		ws.save() if not ws.is_new() else ws.insert()
	finally:
		frappe.flags.in_patch = flag
	return {"cards": len(p["cards"]), "links": sum(len(e) for _c, e in p["cards"]), "shortcuts": len(shortcuts)}


@frappe.whitelist(methods=["POST"])
def rebuild():
	frappe.only_for(("System Manager", "HMIS Administrator", "Workspace Manager"))
	return sync(force=True)
