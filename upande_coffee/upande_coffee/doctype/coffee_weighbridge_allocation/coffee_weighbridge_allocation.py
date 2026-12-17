# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Allocate one weighed load (a Weighbridge Ticket from the PC app) to the next
coffee stage. The handler is chosen by the ticket's load type."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt

from upande_coffee.weighbridge.handlers import HANDLERS, ROW_TOTAL_HANDLERS
from upande_sensors.api import weighing_config


# Set only by upande_coffee.weighbridge.auto around its insert/submit.
AUTO_FLAG = "weighbridge_auto"
TO_CHECK = "To check:"


class CoffeeWeighbridgeAllocation(Document):
	def before_insert(self):
		# auto_allocated posts the intake at once: only the auto path may set it.
		if not frappe.flags.get(AUTO_FLAG):
			self.auto_allocated = 0

	def validate(self):
		if not frappe.flags.get(AUTO_FLAG) and not self.is_new():
			self.auto_allocated = cint(frappe.db.get_value(self.doctype, self.name, "auto_allocated"))
		ticket = self._ticket()
		self.load_type, self.net_kg, self.vehicle = ticket.load_type, flt(ticket.net_kg, 3), ticket.vehicle
		self.party = ticket.party or ticket.party_name
		lt = weighing_config.load_type(ticket.load_type)
		self.handler = lt.allocation_handler if lt else None
		handler = HANDLERS.get(self.handler)
		if not handler:
			frappe.throw(_("Load type {0} has no coffee next step.").format(frappe.bold(ticket.load_type)))
		if ticket.status != "Valid":
			frappe.throw(_("Ticket {0} is void.").format(ticket.name))
		other = frappe.db.get_value(
			"Coffee Weighbridge Allocation",
			{"ticket": ticket.name, "docstatus": ["<", 2], "name": ["!=", self.name or ""]},
		)
		if other:
			frappe.throw(_("Ticket {0} is already allocated in {1}.").format(ticket.name, other))
		if ticket.allocation_status not in ("To Allocate",) and not (
			ticket.allocation_status == "Allocated" and ticket.allocation_name == self.name
		):
			frappe.throw(_("Ticket {0} is {1}, not waiting for allocation.").format(ticket.name, ticket.allocation_status))

		handler.validate(self, ticket)
		self.allocated_kg = flt(self.allocated_kg, 3)
		self.difference_kg = flt(self.net_kg - self.allocated_kg, 3)
		if self.handler in ROW_TOTAL_HANDLERS:
			tol = flt(frappe.db.get_single_value("Coffee Settings", "weighbridge_tolerance_kg"))
			tol = tol if tol > 0 else 5
			if abs(self.difference_kg) > tol:
				frappe.throw(
					_("The rows add up to {0} kg but the ticket net is {1} kg ({2} kg off; tolerance {3} kg).").format(
						self.allocated_kg, self.net_kg, self.difference_kg, tol)
				)

	def on_submit(self):
		from upande_sensors.api.weighbridge import set_allocated

		# Lock the ticket row: a second allocator (or a void) arriving at the same
		# moment waits here, then sees the ticket already taken.
		ticket = frappe.db.get_value(
			"Weighbridge Ticket", self.ticket, ["name", "status", "allocation_status"], as_dict=True, for_update=True
		)
		if ticket.status != "Valid" or ticket.allocation_status != "To Allocate":
			frappe.throw(_("Ticket {0} can no longer be allocated ({1}, {2}).").format(ticket.name, ticket.status, ticket.allocation_status))
		other = frappe.db.get_value(
			"Coffee Weighbridge Allocation", {"ticket": self.ticket, "docstatus": 1, "name": ["!=", self.name]}
		)
		if other:
			frappe.throw(_("Ticket {0} is already allocated in {1}.").format(self.ticket, other))
		HANDLERS[self.handler].on_submit(self)
		set_allocated(self.ticket, self.doctype, self.name, self.allocated_kg)
		self._stamp_lot()
		# the "To check:" note was for the office; allocated now, it has done its job
		flag = frappe.db.get_value("Weighbridge Ticket", self.ticket, "allocation_flag")
		if (flag or "").startswith(TO_CHECK):
			frappe.db.set_value("Weighbridge Ticket", self.ticket, "allocation_flag", None, update_modified=False)

	def on_cancel(self):
		from upande_sensors.api.weighbridge import release_allocation

		HANDLERS[self.handler].on_cancel(self)
		release_allocation(self.ticket)
		self._unstamp_lot()

	def _stamp_lot(self):
		"""Keep the outturn lot this load moved, and put it on the ticket's Batch / lot
		when the operator left that empty (a lot picked at the bridge is kept)."""
		from upande_coffee.weighbridge.lots import outturn_for

		lot = outturn_for(self)
		if not lot:
			return
		self.db_set("outturn", lot, update_modified=False)
		if not (frappe.db.get_value("Weighbridge Ticket", self.ticket, "batch") or "").strip():
			frappe.db.set_value("Weighbridge Ticket", self.ticket, "batch", lot, update_modified=False)
			self.db_set("ticket_lot_written", 1, update_modified=False)

	def _unstamp_lot(self):
		"""Take back only the lot this allocation wrote onto the ticket."""
		if cint(self.ticket_lot_written) and frappe.db.get_value("Weighbridge Ticket", self.ticket, "batch") == self.outturn:
			frappe.db.set_value("Weighbridge Ticket", self.ticket, "batch", "", update_modified=False)

	def _ticket(self):
		if not self.ticket:
			frappe.throw(_("Choose the weighbridge ticket."))
		return frappe.get_doc("Weighbridge Ticket", self.ticket)
