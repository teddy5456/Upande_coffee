import frappe

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		frappe.local.flags.redirect_location = "/login?redirect-to=/coffee-nursery"
		raise frappe.Redirect
	if not frappe.has_permission("Nursery Lot", "read"):
		frappe.throw("You need access to Nursery Lot to open the nursery dashboard.", frappe.PermissionError)
	context.no_cache = 1
	context.csrf_token = frappe.sessions.get_csrf_token()
	if getattr(frappe.local, "response_headers", None) is not None:
		frappe.local.response_headers["Cache-Control"] = "no-store, must-revalidate"
