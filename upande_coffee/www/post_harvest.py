import frappe

from upande_coffee.api.post_harvest import ROLES

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/post-harvest"
		raise frappe.Redirect
	if not ROLES & set(frappe.get_roles()):
		frappe.throw("You need a coffee role (Coffee Harvest User or Manager, Coffee Clerk or Receiver) to open Post Harvest.",
			frappe.PermissionError)
	context.no_cache = 1
	context.csrf_token = frappe.sessions.get_csrf_token()
	if getattr(frappe.local, "response_headers", None) is not None:
		frappe.local.response_headers["Cache-Control"] = "no-store, must-revalidate"
