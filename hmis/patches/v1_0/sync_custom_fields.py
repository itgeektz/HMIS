def execute():
	from hmis.setup.custom_fields import install_custom_fields
	from hmis.setup.install import create_roles

	create_roles()
	install_custom_fields()
