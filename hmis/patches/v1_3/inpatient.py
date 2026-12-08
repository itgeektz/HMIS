def execute():
	from hmis.ip.seed import seed_all
	from hmis.setup.custom_fields import install_custom_fields
	from hmis.setup.install import backfill_single_defaults, create_roles

	create_roles()
	install_custom_fields()
	backfill_single_defaults("HMIS IP Settings")
	seed_all()
