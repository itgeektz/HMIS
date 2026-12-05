"""ICD-11 lookup: local Medical Code table first, WHO ICD API as fallback.

Load codes locally (recommended for offline sites) with
``bench --site x execute hmis.api.icd11.import_csv --kwargs "{'path': '/path/LinearizationMiniOutput-MMS-en.txt'}"``
using the WHO "simple tabulation" export.
"""

from __future__ import annotations

import csv

import frappe
from frappe.utils import cint, now_datetime

from hmis import compat
from hmis.engine import icd11

STANDARD = "ICD-11"
TOKEN_KEY = "hmis:who_icd_token"


def ensure_standard():
	if compat.doctype_exists("Medical Code Standard") and not frappe.db.exists("Medical Code Standard", STANDARD):
		frappe.get_doc({"doctype": "Medical Code Standard", "medical_code": STANDARD}).insert(ignore_permissions=True)


@frappe.whitelist()
def validate_code(code):
	try:
		p = icd11.parse(code)
		return {"valid": True, "code": p.raw, "stem": p.stem, "chapter": p.chapter, "chapter_title": p.chapter_title}
	except icd11.ICD11Error as e:
		return {"valid": False, "error": str(e)}


@frappe.whitelist()
def search(txt, limit=20):
	txt = (txt or "").strip()
	if len(txt) < 2:
		return []
	out = []
	if compat.doctype_exists("Medical Code"):
		like = f"%{txt}%"
		out = frappe.db.sql(
			"""select code, description from `tabMedical Code`
			where medical_code_standard = %s and (code like %s or description like %s)
			order by (code = %s) desc, length(code) limit %s""",
			(STANDARD, like, like, txt.upper(), cint(limit)),
			as_dict=True,
		)
	if out:
		return [{"code": r.code, "title": r.description, "source": "local"} for r in out]
	return _who_search(txt, cint(limit))


def _who_token(s):
	cached = frappe.cache().get_value(TOKEN_KEY)
	if cached:
		return cached
	import requests

	secret = compat.get_password("HMIS Settings", "HMIS Settings", "who_icd_client_secret")
	r = requests.post(
		"https://icdaccessmanagement.who.int/connect/token",
		data={"client_id": s.who_icd_client_id, "client_secret": secret, "scope": "icdapi_access", "grant_type": "client_credentials"},
		timeout=10,
	)
	r.raise_for_status()
	data = r.json()
	frappe.cache().set_value(TOKEN_KEY, data["access_token"], expires_in_sec=max(int(data.get("expires_in", 3600)) - 120, 60))
	return data["access_token"]


def _who_search(txt, limit):
	s = frappe.get_cached_doc("HMIS Settings")
	if not s.who_icd_client_id:
		return []
	import re

	import requests

	try:
		token = _who_token(s)
		r = requests.get(
			f"https://id.who.int/icd/release/11/{s.icd_release or '2024-01'}/mms/search",
			params={"q": txt, "flatResults": "true", "highlightingEnabled": "false"},
			headers={"Authorization": f"Bearer {token}", "API-Version": "v2", "Accept-Language": s.icd_language or "en", "Accept": "application/json"},
			timeout=10,
		)
		r.raise_for_status()
	except Exception:
		frappe.log_error(title="WHO ICD-11 search failed")
		return []
	out = []
	for e in (r.json().get("destinationEntities") or [])[:limit]:
		code = e.get("theCode")
		if code and icd11.is_valid(code):
			out.append({"code": code, "title": re.sub("<[^>]+>", "", e.get("title") or ""), "source": "who"})
	return out


def import_csv(path, delimiter="\t"):
	"""Import the WHO MMS tabulation (columns include Code and Title)."""
	ensure_standard()
	count = 0
	with open(path, encoding="utf-8-sig") as fh:
		for row in csv.DictReader(fh, delimiter=delimiter):
			code = (row.get("Code") or "").strip()
			title = (row.get("Title") or "").lstrip("- ").strip()
			if not code or not icd11.is_valid(code):
				continue
			if frappe.db.exists("Medical Code", {"code": code, "medical_code_standard": STANDARD}):
				continue
			frappe.get_doc(
				{"doctype": "Medical Code", "medical_code_standard": STANDARD, "code": code, "description": title[:140]}
			).insert(ignore_permissions=True, ignore_if_duplicate=True)
			count += 1
			if count % 500 == 0:
				frappe.db.commit()
	frappe.db.commit()
	print(f"Imported {count} ICD-11 codes at {now_datetime()}")
	return count

