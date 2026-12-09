"""Static configuration shared by hooks and code (must not touch the database)."""

PROTECTED_DOCTYPES = [
	"Patient Encounter",
	"Vital Signs",
	"Lab Test",
	"Clinical Procedure",
	"Patient Medical Record",
	"Inpatient Record",
	"Patient Visit",
	"Therapy Session",
	"Patient Assessment",
	"Radiology Examination",
	"Sample Collection",
]

# candidate field names per concept; first one that exists on the doctype wins
PATIENT_FIELDS = ("patient",)
COMPANY_FIELDS = ("company",)
DEPARTMENT_FIELDS = ("medical_department", "department")
PRACTITIONER_FIELDS = ("practitioner", "ref_practitioner", "healthcare_practitioner")

ROLES = {
	"HMIS Administrator": "Configures the HMIS",
	"HMIS Front Desk": "Issues tokens, registers patients, books appointments",
	"HMIS Nurse": "Records vitals and nursing notes",
	"Physician": "Consults, diagnoses and orders",
	"Medical Records Officer": "Record authority: approves access, reviews audit",
	"HMIS Billing": "Raises payer and patient invoices",
	"HMIS Pharmacist": "Dispenses and returns medicines",
	"HMIS Claims Reviewer": "Reviews flagged SHA claims (maker-checker)",
	"HMIS Housekeeping": "Cleans and releases beds",
	"HMIS Security": "Checks gate passes at the exit",
	"HMIS Share Approver": "Holds / releases doctor share, confirms rejection reasons, approves payouts",
	"HMIS Medical Director": "Senior medical team: confirms doctor-caused rejection reasons",
	"HMIS Phlebotomist": "Generates sample numbers, labels, collects and dispatches samples (LAB_COLLECT, LAB_LABEL_REPRINT)",
	"HMIS Lab Reception": "Receives or rejects samples at the lab (LAB_RECEIVE, LAB_REJECT)",
	"HMIS Lab Technologist": "Runs tests, enters and verifies results, handles outsourced tests",
	"HMIS Pathologist": "Authorises and releases lab results, amends released results",
	"HMIS Medical Superintendent": "Co-signs the release of amended lab results (LAB_AMEND_RELEASE_COSIGN)",
}

# Encounter order tables across healthcare versions and hms_tz:
# (table fieldname, order kind, field holding the template/item, template doctype)
ORDER_TABLES = [
	("drug_prescription", "Drug", ("drug_code", "medication"), ("Item", "Medication")),
	("lab_test_prescription", "Lab", ("lab_test_code",), ("Lab Test Template",)),
	("procedure_prescription", "Procedure", ("procedure",), ("Clinical Procedure Template",)),
	("radiology_procedure_prescription", "Radiology", ("radiology_examination_template",), ("Radiology Examination Template",)),
	("therapies", "Therapy", ("therapy_type",), ("Therapy Type",)),
]

ORDER_CHILD_DOCTYPES = [
	"Drug Prescription",
	"Lab Prescription",
	"Procedure Prescription",
	"Radiology Procedure Prescription",
	"Therapy Plan Detail",
]
