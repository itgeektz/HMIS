"""The HMIS workspace is generated from the code: every HMIS doctype (not child tables), page and report is on it,
rebuilding does not duplicate anything, and a user's edits are kept when the sync is switched off."""

import json

import frappe

from hmis import compat
from hmis.setup import workspace as W
from hmis.tests import fixtures as fx

Base = compat.get_test_base()


class TestWorkspace(Base):
	def setUp(self):
		frappe.set_user("Administrator")
		fx.settings_set(workspace_auto_sync=1)

	def _links(self):
		ws = frappe.get_doc("Workspace", W.WORKSPACE)
		return ws, [(d.link_type, d.link_to) for d in ws.links if d.type == "Link"]

	def test_everything_in_the_code_is_on_the_workspace(self):
		W.sync()
		ws, links = self._links()
		on = {t for _k, t in links}
		modules = [m for m in W.OWN_MODULES if frappe.db.exists("Module Def", m)]
		missing = [d for d in frappe.get_all("DocType", filters={"module": ("in", modules), "istable": 0}, pluck="name") if d not in on]
		self.assertEqual(missing, [], "doctypes missing from the HMIS workspace")
		pages = set(frappe.get_all("Page", filters={"module": ("in", modules)}, pluck="name"))
		self.assertEqual(pages - {s.link_to for s in ws.shortcuts}, set())
		reports = set(frappe.get_all("Report", filters={"module": ("in", modules), "is_standard": "Yes", "disabled": 0}, pluck="name"))
		self.assertEqual(reports - on, set())
		self.assertEqual(ws.shortcuts[0].link_to, "opd-desk")
		cards = [d.label for d in ws.links if d.type == "Card Break"]
		blocks = json.loads(ws.content)
		self.assertEqual([b["data"]["card_name"] for b in blocks if b["type"] == "card"], cards)
		self.assertEqual({b["data"]["shortcut_name"] for b in blocks if b["type"] == "shortcut"}, {s.label for s in ws.shortcuts})
		for c in ws.links:
			if c.type == "Card Break":
				self.assertGreater(c.link_count, 0)
		self.assertIn("HMIS Refund", on)
		self.assertIn("Patient", on)  # Frappe Health doctypes placed next to HMIS ones
		self.assertIn("Settings", cards)

	def test_new_doctype_appears_and_rebuild_is_idempotent(self):
		W.sync()
		_ws, before = self._links()
		self.assertEqual(len(before), len(set(before)))
		name = "HMIS Workspace Probe"
		if not frappe.db.exists("DocType", name):
			frappe.get_doc({"doctype": "DocType", "name": name, "module": "HMIS Finance", "custom": 1, "fields": [{"fieldname": "title", "fieldtype": "Data",
				"label": "Title"}], "permissions": [{"role": "System Manager", "read": 1}]}).insert(ignore_permissions=True)
		W.sync()
		_ws, after = self._links()
		self.assertIn(("DocType", name), after)
		self.assertEqual(len(after), len(set(after)))
		W.sync()
		self.assertEqual(len(self._links()[1]), len(after))
		frappe.delete_doc("DocType", name, force=1, ignore_permissions=True)  # a table: MariaDB commits it, so remove it
		W.sync()
		self.assertNotIn(("DocType", name), self._links()[1])

	def test_edits_kept_when_sync_is_off(self):
		W.sync()
		frappe.db.set_value("Workspace", W.WORKSPACE, "sequence_id", 42)
		fx.settings_set(workspace_auto_sync=0)
		self.assertIsNone(W.sync())
		self.assertEqual(frappe.db.get_value("Workspace", W.WORKSPACE, "sequence_id"), 42)
		self.assertTrue(W.rebuild())  # the button still rebuilds on demand
		self.assertEqual(frappe.db.get_value("Workspace", W.WORKSPACE, "sequence_id"), 1)
