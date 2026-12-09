# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class CoffeeSettings(Document):
	def onload(self):
		# Weighbridge tab: the weighing settings live on Sensor Settings (see weighbridge/settings_door.py)
		from upande_coffee.weighbridge import settings_door

		settings_door.load(self)
		self.weighbridge_loaded = 1

	def validate(self):
		from upande_coffee.post_harvest import bins
		from upande_coffee.weighbridge import settings_door

		bins.check_settings(self)
		settings_door.save(self)  # writes them to Sensor Settings; nothing is stored here

	def on_update(self):
		from upande_coffee.weighbridge import settings_door

		settings_door.load(self)  # so the saved form shows them again
		self.weighbridge_loaded = 1
