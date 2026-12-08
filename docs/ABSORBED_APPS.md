# Apps merged into HMIS

From version 2.0, HMIS contains the code of three apps that used to be installed next to it.
A site needs only Frappe, ERPNext, HRMS and HMIS.

| App | Status | Where it lives in HMIS | Licence |
|---|---|---|---|
| Frappe Health (`healthcare`), upstream version 15.3.1 | Merged (2.0.0b1) | module **Healthcare**, `hmis/healthcare/` | GPL-3.0 |
| hms_tz (incl. NHIF) | In progress | modules **Hms Tz** and **NHIF** | MIT |
| regency | In progress | `hmis/regency/` | MIT |

HMIS is now licensed GPL-3.0 (see `license.txt` and `NOTICE.md`).

## What stays the same

* Doctype names, module names and field names are unchanged, so existing records, links, reports and
  permissions keep working and no data is copied.
* Python paths change from `healthcare.healthcare.…` to `hmis.healthcare.…`. HMIS maps the old
  whitelisted path of `update_status` so cached browser code keeps working; custom apps that import
  `healthcare.…` must change their imports.

## Moving an existing site

1. Back up the site.
2. Update HMIS on the bench and run `bench --site <site> migrate`.
   HMIS removes `healthcare` from the site's installed apps (tables and data stay), re-points the
   **Healthcare** module to HMIS, copies the patch history, and stops with "Run migrate again".
3. Run `bench --site <site> migrate` again. It finishes the schema sync from HMIS.
4. Optionally remove the old app from the bench: `bench remove-app healthcare` (only after every site
   on the bench is migrated).

Patches of Frappe Health are carried as `hmis.healthcare.patches.*`; the ones a site already ran
under the old name are marked as done and are not re-run.

## Frappe versions

The merged Frappe Health code is upstream's version-15 line. Upstream does not support that line on
Frappe v14; in HMIS it passes the HMIS test suite on v14 with one fix (Event has no "Cancelled" status
on v14), and v14 remains best effort. v15 is the reference; v16 and develop are tested in CI.
