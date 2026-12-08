# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
from hmis.healthcare.setup import (
	setup_code_sysem_for_version,
	setup_fhir_code_systems,
	setup_non_fhir_code_systems,
)


def execute():
	setup_code_sysem_for_version()
	setup_non_fhir_code_systems()
	setup_fhir_code_systems()
