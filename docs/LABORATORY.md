# Laboratory

Built from *Laboratory Module: Issues and Enhancement Specification* (rev 3, 8 Dec 2026). Only the
logic is taken from that document, not ZiomedX screens: separate number series for bills,
samples and lab tests, with the sample linked to the individual bill lines.

Switch it on in **HMIS Lab Settings > Use the HMIS lab workflow**. With it on, HMIS creates lab
tests when samples are received, so Healthcare's own "create lab test on invoice submit" and
"create sample collection" settings are turned off.

## Three records, three number series

| Record | Number | Status | Created |
|---|---|---|---|
| Bill (Sales Invoice) | billing series | payment only; the form shows a summary built from the tests, e.g. "3 tests: 1 released, 1 in run, 1 awaiting sample" | at billing |
| **HMIS Lab Sample** (one tube) | **sample series**: Default `branch code + YYYYMMDD + S + 5 digits` (`NWH20261208S00001`), or Custom | Labelled, Issued to Ward, Collected, Handed Over, Dispatched, Received, Rejected, Sent Out, Cancelled | when labels are generated, never at ordering |
| **Lab Test** (one per test) | **Lab Test Number**: `LT-` + YYMMDD + `-` + 5 digits (configurable) | Received, In Run, Result Entered, Verified L1/L2, Released, Amending, Outsourced: Pending / Sent / Result Received, Cancelled | when its sample is received, or when it is dispatched as outsourced |

Each ordered test is an **HMIS Lab Request**, created from a bill line (OP) or an HMIS IP Charge
(IPD). The request carries the bill and bill line. The sample and the lab test reference the bill
and never change its status. Cancelling or returning a bill line, or reversing an IPD charge,
cancels only that test, and only before a result is entered. After that, use Amend.

## Masters

* **Lab Test Template** gets these fields: specimen type, container, collection quantity, TAT,
  outsourced, default external lab and verification levels. A test without specimen and container
  cannot get a sample number. Starter specimen types (each with a default container), containers
  and rejection reasons are seeded.
* **HMIS Collection Point**: OP counters and IPD wards (linked to a nursing station), with an
  optional branch code and the IPD label setting (lab issues labels / ward prints labels).
* **Branch code**: *Lab Branch Code* on the Company, which a collection point can override.
* **HMIS Analyser**: interface, maximum sample-ID length and digits-only flag. HMIS Lab Settings
  refuses a sample-number format that a connected analyser of that company cannot read.
* **HMIS External Lab**, **HMIS Sample Rejection Reason**.

## Workflow and screens

| Screen | What happens | Spec |
|---|---|---|
| **Sample Collection** (`/app/lab-collection`), OP and IPD views | Tests are grouped by patient, episode, order, specimen and container. A matching labelled sample is reused. New samples stay selected so you can collect straight away. Specimen and container show on every row. The ward scans the wristband before Collected, and the actual collection time is kept. Hand over with a printed list. **Dispatch** has one *Outsourced* box, ticked when every selected test is outsourced in the master. A route that differs from the master is logged as a manual override. De-Collect works only before receipt. There is no Merge, and the number never changes. | LAB-002–006, 012, 016, 018–020 |
| **Sample Reception** (`/app/lab-reception`) | Scan a tube to Receive or Reject it (with a reason). Scan a handover number, then its tubes, to receive them together; missing tubes are reported. Rejected tests return as *Awaiting Recollection* and get a new number linked to the rejected one. Repeated rejections alert pathologists. | LAB-021 |
| **Lab Tests** (`/app/lab-tests`) | One row per test, filtered by status, section, analyser, patient, bill or sample (scan). Bulk Load to run / Verify / Release / Send back / Amend are applied test by test, and skipped tests are named with the reason. TAT overdue is flagged. | LAB-001, 011, 022 |
| **Outsourced Investigations** (`/app/lab-outsourced`) | Select tests from any orders, then choose the centre (required), expected date and remarks, and click *Mark as Outsourced*. | LAB-008 |
| **Lab Test form** | Enter results. Verification and release refuse unsaved changes. Outsourced tests take typed results **or** an uploaded PDF/image (up to 15 MB), never both. | LAB-007, 009, 013 |

Results open after *Load to run*, or immediately after receipt if *Allow result entry without
Proceed to Result* is on (one setting for the whole installation). Receipt itself is never
skipped.

**Release** stores a result version (HMIS Lab Result Version) and submits the Lab Test.
**Send back** before release returns the result to entry with a reason and clears its
verifications. **Amend** after release opens version 2 with a required addendum. Version 1 stays
the released result until version 2 is verified and released. Releasing an amended result needs a
co-sign by the role in settings (default *HMIS Medical Superintendent*). The ordering doctor is
then notified, and the report prints "Amended report" with the addendum. Only one amendment can be
open per test.

## Printing

* **HMIS Sample Label** (50 × 25 mm): patient, bed, barcode, sample number, specimen,
  container and tests. Every reprint is logged and keeps the same number.
* **HMIS Sample Handover List**: tubes, patients, collection times, nurse and porter.
* **Lab report**: only the tests you selected, and only released ones. Each test shows its own
  release time and signatory. Uploaded external reports print on their own. Sections can start a
  new page, and the header (hospital, patient, bills) repeats on every page.

## Audit

Every action writes an **HMIS Lab Event**: generated, label printed / reprinted, issued,
collected, de-collected, handed over, dispatched (route, override), received, rejected, sent to
centre, proceed skipped, result saved, verified, sent back, released, amended, cancelled, and
overdue labels or handovers.

## Roles

HMIS Phlebotomist (collect, label), HMIS Lab Reception (receive, reject), HMIS Lab Technologist
(run, enter, verify, outsource), HMIS Pathologist (release, amend), HMIS Medical Superintendent
(co-sign amended releases). Ward nurses (HMIS Nurse) can collect and hand over but not enter
results.

## Loading your data

* `hmis.lab.importer.propose_rows(rows)` turns a hospital sheet (Department, Item, Sample type,
  Container, Item code, TAT, Collection qty) into proposed specimen and container values, flagging
  rows to review.
* `hmis.lab.importer.import_mapping(file_url, sheet)` applies the reviewed sheet to Lab Test
  Templates.
* `hmis.lab.importer.import_analysers(file_url)` loads an equipment sheet as HMIS Analysers.
  Fill in the interface and maximum sample-ID length from each vendor's LIS specification.

## Not in this release

* Analyser interfaces: HL7 and ASTM result import. The masters hold what an interface needs.
* Profile release as a whole across several lab tests on one bill line. Today a grouped template
  is one lab test.
