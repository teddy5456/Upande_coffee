import frappe

from upande_coffee.weighbridge.dashboard import VIEW_ROLES

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/coffee-weighbridge"
		raise frappe.Redirect
	if not VIEW_ROLES & set(frappe.get_roles()):
		frappe.throw("You need a coffee or weighbridge role to open the weighbridge dashboard.", frappe.PermissionError)
	context.no_cache = 1
	context.csrf_token = frappe.sessions.get_csrf_token()
	if getattr(frappe.local, "response_headers", None) is not None:
		frappe.local.response_headers["Cache-Control"] = "no-store, must-revalidate"
