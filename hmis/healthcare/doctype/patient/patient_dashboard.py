# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
from frappe import _


def get_data(data=None):
	return {
		"heatmap": True,
		"heatmap_message": _(
			"This is based on transactions against this Patient. See timeline below for details"
		),
	}
