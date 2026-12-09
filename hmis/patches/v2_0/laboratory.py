"""HMIS laboratory module: roles, custom fields, starter masters (the workflow stays off until enabled)."""


def execute():
	from hmis.lab.seed import seed
	from hmis.setup.custom_fields import install_custom_fields
	from hmis.setup.install import create_roles

	create_roles()
	install_custom_fields()
	seed()
