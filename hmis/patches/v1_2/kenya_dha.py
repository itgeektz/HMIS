def execute():
	from hmis.setup.custom_fields import install_custom_fields
	from hmis.setup.install import backfill_single_defaults, create_roles, seed_sha_starter

	create_roles()
	install_custom_fields()
	backfill_single_defaults("DHA Settings")
	seed_sha_starter()
