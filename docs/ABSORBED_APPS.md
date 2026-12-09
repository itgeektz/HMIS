# Apps merged into HMIS

From version 2.0, HMIS contains the code of three apps that used to be installed next to it.
A site needs only Frappe, ERPNext, HRMS and HMIS.

| App | Status | Where it lives in HMIS | Licence |
|---|---|---|---|
| Frappe Health (`healthcare`), upstream version 15.3.1 | Merged (2.0.0b1) | module **Healthcare**, `hmis/healthcare/` | GPL-3.0 |
| hms_tz (incl. NHIF) | Merged as the Tanzania pack (2.0.0b2); logic from its copies of 22 Healthcare doctypes sorted into global hospital rules and NHIF rules, see [TANZANIA_PACK.md](TANZANIA_PACK.md) | modules **Hms Tz** and **NHIF**, `hmis/hms_tz/`, `hmis/nhif/`, glue in `hmis/tz/` | MIT |
| regency | Merged as the optional "Sales Orders from Encounters" workflow (2.0.0b2) | module **Regency**, `hmis/regency/` | MIT |

HMIS is now licensed GPL-3.0 (see `license.txt` and `NOTICE.md`).

## What stays the same

* Doctype names, module names and field names are unchanged, so existing records, links, reports and
  permissions keep working and no data is copied.
* Python paths change from `healthcare.healthcare.…` to `hmis.healthcare.…`. HMIS maps the old
  whitelisted path of `update_status` so cached browser code keeps working; custom apps that import
  `healthcare.…` must change their imports.

## Moving an existing site

Back up first. Move **every site on a bench together**: Frappe maps a module name (Healthcare,
Hms Tz, NHIF, Regency) to one app for the whole bench, and once HMIS is on the bench it owns them.
`bench get-app` adds HMIS at the end of `sites/apps.txt`, which is what makes HMIS win; keep it after
the old apps until they are removed.

### A. Site without HMIS (healthcare / hms_tz / regency only)

1. `bench get-app hmis <repo>` (HMIS is listed after the old apps in `sites/apps.txt`).
2. `bench --site <site> install-app hmis`. HMIS then:
   * takes healthcare, hms_tz and regency off the site (their tables and data stay);
   * carries their patch history over and runs the Frappe Health data patches this site never ran,
     renames first (e.g. *Medical Code* -> *Code Value*, *Medical Code Standard* -> *Code System*,
     codification rows renamed) and the rest after the doctypes are synced;
   * switches on the Tanzania pack, the regency workflow and the hospital rules for a site that ran
     hms_tz / regency, and installs the hms_tz fields and property setters.
3. `bench --site <site> migrate`.

Tested on Frappe v14 with Frappe Health 14.1.3, hms_tz 14.12.0 and regency: patients, practitioners,
encounters with codification rows, insurance companies and the old ICD-10 codes came across
(the code A09 became Code Value "ICD-10 A09"), modules moved to HMIS and the switches came on.

### B. Site that already runs HMIS 1.x next to healthcare

1. Update HMIS on the bench and run `bench --site <site> migrate`. HMIS takes the old apps off the
   site, re-points their modules and patch history, and stops with "Run migrate again".
2. Run `bench --site <site> migrate` again.

### After all sites on the bench are moved

`bench remove-app healthcare` (and hms_tz / regency). Until then Frappe warns that module `healthcare`
is found in two apps.

Patches of Frappe Health are carried as `hmis.healthcare.patches.*`; the ones a site already ran
under the old name are marked as done and are not re-run. Data patches of hms_tz are not carried: a
site moving from hms_tz already ran them.

## Frappe Health's own tests

Frappe Health's 69 test modules were run inside HMIS on a v15 site with only ERPNext, HRMS and HMIS
(ERPNext test records loaded, run with `--skip-before-tests`). 61 modules pass, including
appointments' scheduling paths, inpatient record, inpatient medication orders and entries, nursing
tasks, service requests, patient, encounter and history settings. The 21 remaining errors, in 8
modules, all come from the test site rather than from the merged code: the ERPNext test company
books in INR while the test price list is in USD, and some ERPNext fixtures (fiscal year 2013,
payment terms) are missing. HMIS's own *require ICD-11 diagnosis on submit* rule was switched off for
this run because upstream tests submit encounters without a diagnosis. The upstream tests are not
kept in the repository (CI would need ERPNext's full test fixtures); the HMIS suite covers the
merged code in CI.

## Frappe versions

The merged Frappe Health code is upstream's version-15 line. Upstream does not support that line on
Frappe v14; in HMIS it passes the HMIS test suite on v14 with one fix (Event has no "Cancelled" status
on v14), and v14 remains best effort. v15 is the reference; v16 and develop are tested in CI.
