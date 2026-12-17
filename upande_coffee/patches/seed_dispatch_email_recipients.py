import frappe

# who got the dispatch email from the live stand-in (Server Script "Coffee Dispatch email (hotfix)")
RECIPIENTS = """pkanda@endebesscoffee.com
koskey@lokitelaorchards.com
guchu@endebesscoffee.com
kimanthi@endebesscoffee.com
tarus@endebesscoffee.com
austin@upande.com
peter@endebesscoffee.com"""


def execute():
	"""Fill Coffee Settings → Dispatch Emails once, only where it is blank and those users exist."""
	frappe.reload_doc("upande_coffee", "doctype", "coffee_settings")
	if frappe.db.get_single_value("Coffee Settings", "dispatch_email_recipients"):
		return
	keep = [e for e in RECIPIENTS.split() if frappe.db.exists("User", {"name": e, "enabled": 1})]
	if keep:
		frappe.db.set_single_value("Coffee Settings", "dispatch_email_recipients", "\n".join(keep))
