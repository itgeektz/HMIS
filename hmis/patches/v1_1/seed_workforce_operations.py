def execute():
	from hmis.hr.staff import sync_all
	from hmis.setup.install import seed_workforce_and_operations

	seed_workforce_and_operations()
	sync_all()
