def execute():
	from hmis.setup.install import seed_settings

	seed_settings(only_missing=True)
