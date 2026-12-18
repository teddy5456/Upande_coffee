app_name = "upande_coffee"
app_title = "Upande Coffee"
app_publisher = "Upande"
app_description = "Coffee farm operations: harvest, drying, outturn and payments"
app_email = "teddy@upande.com"
app_license = "mit"
required_apps = ["erpnext", "upande_core", "upande_sensors"]

# Fixtures
# --------
fixtures = [
	{
		"doctype": "Parchment Type",
		"filters": [["name", "in", ["P1", "P2", "P3", "PL", "Mbuni", "Naturals", "Estate Cured", "Anaerobic"]]],
	},
	{
		"doctype": "Workflow State",
		"filters": [["name", "in", ["Draft", "Pending Weigh Approval", "Weighed", "Received"]]],
	},
	{
		"doctype": "Workflow Action Master",
		"filters": [["name", "in", ["Submit for Weighing", "Approve Weight", "Send Back", "Receive", "Weigh", "Weigh by Ticket", "Unweigh"]]],
	},
	{
		"doctype": "Workflow",
		"filters": [["name", "in", ["Harvest Pickup Flow"]]],
	},
	# Quality: native Quality Inspection replaces custom quality doctypes.
	{
		"doctype": "Quality Inspection Parameter",
		"filters": [["name", "in", ["Moisture %", "Floaters %", "Foreign Matter %", "Defect Count",
			"Screen Size", "Water Activity", "Bag Weight kg", "Cup Score", "Bean Colour"]]],
	},
	{
		"doctype": "Quality Inspection Template",
		"filters": [["name", "in", ["Coffee Cherry Intake", "Coffee Drying", "Coffee Outturn",
			"Coffee Parchment (Pre-Mill)", "Coffee Dispatch", "Coffee Cupping"]]],
	},
	# The Coffee workspace is this one block (same design as Roses Production).
	{"doctype": "Custom HTML Block", "filters": [["name", "=", "Coffee Navigation"]]},
	# pickers are paid by Payment Entry with the Harvester as the party
	{"doctype": "Party Type", "filters": [["name", "=", "Harvester"]]},
]

# Installation / migration
# ------------------------
after_install = "upande_coffee.setup.after_install"
# Only custom fields auto-run on migrate. Endebess service items, price list,
# tax template, Grower Type attribute, and -OG grade variants are all created
# manually in the UI. Point Coffee Settings at whatever names you use; the
# code reads from there — nothing is hardcoded. Optional one-shot installers
# still exist (upande_coffee.endebess_setup.run, endebess_variants.run) for
# sites that want a scripted seed.
after_migrate = [
	"upande_coffee.custom_fields.create_coffee_custom_fields",
	"upande_coffee.custom_fields.relax_foreign_mandatory_fields",
	"upande_coffee.parchment.setup_parchment_types",
	"upande_coffee.desk.ensure_desktop_icon",
	"upande_coffee.weighbridge.setup.after_migrate",
	"upande_coffee.sales.setup.after_migrate",
	"upande_coffee.post_harvest.bins.seed",
	"upande_coffee.post_harvest.anaerobic.ensure_group",
	"upande_coffee.dispatch.ensure_truck_fields_up_front",
]

# Weights & Scales (upande_sensors): what a weighed coffee load is allocated to.
# Labels appear in Sensor Settings → Weights & Scales → Load Types → Next Step.
weighbridge_allocation_handlers = {
	"Coffee Cherry Intake": "upande_coffee.weighbridge.handlers",
	"Coffee Drying Removal": "upande_coffee.weighbridge.handlers",
	"Coffee Internal Intake": "upande_coffee.weighbridge.handlers",
	"Coffee Outgrower Intake": "upande_coffee.weighbridge.handlers",
	"Coffee Dispatch": "upande_coffee.weighbridge.handlers",
	"Coffee Bin Transfer": "upande_coffee.weighbridge.handlers",
}

# Lists the weighbridge PC caches for trip links (open pickups, bins, bookings).
weighbridge_pull_extras = ["upande_coffee.weighbridge.extras.pull_extras"]

# A new ticket whose trip links name what the truck carried is allocated (and
# posted) by itself; a failure stays To Allocate with a "To check:" flag.
weighbridge_auto_allocate = ["upande_coffee.weighbridge.auto.auto_allocate"]

# DocType JS shipped from the app (no site Client Scripts).
# sales_order.js is loaded on every SO but every handler bails immediately
# when business_unit doesn't contain "endebess" — no side effects for other
# tenants. First action on refresh is to force-hide the Endebess tab so
# non-Endebess users see zero UI change.
app_include_js = "/assets/upande_coffee/js/coffee_selling.js?v=4"
doctype_js = {
	"Delivery Note": "public/js/delivery_note.js",
	"Sales Invoice": "public/js/sales_invoice.js",
	"Sales Order":   ["public/js/sales_order.js", "public/js/sales_order_reservation.js"],
}

# Extend standard doctype classes
# ------------------------------
# Delivery Note: ERPNext's reserved-batch check compared per batch on coffee trucks (overrides/delivery_note.py)
extend_doctype_class = {
	"Delivery Note": ["upande_coffee.overrides.delivery_note.CoffeeDeliveryNote"],
}

# Document Events
# ---------------
doc_events = {
	"Harvest Pickup": {
		"validate": "upande_coffee.weighbridge.handlers.guard_pickup_moves",
		"on_submit": "upande_coffee.upande_coffee.doctype.harvest_pickup.harvest_pickup.on_submit_create_stock_entry",
		"on_cancel": "upande_coffee.upande_coffee.doctype.harvest_pickup.harvest_pickup.on_cancel_reverse_stock_entry",
	},
	"Drying Assignment": {
		"on_submit": "upande_coffee.upande_coffee.doctype.drying_assignment.drying_assignment.on_submit_create_repack",
		"on_cancel": "upande_coffee.upande_coffee.doctype.drying_assignment.drying_assignment.on_cancel_reverse_repack",
	},
	# Booking doctype was removed — outgrowers now go through Sales Order.
	"Outturn Statement": {
		"on_submit": [
			"upande_coffee.upande_coffee.doctype.outturn_statement.outturn_statement.on_submit_create_milled_stock",
			# a re-done statement takes its quality report with it
			"upande_coffee.upande_coffee.doctype.coffee_quality_analysis.coffee_quality_analysis.statement_relink_reports",
		],
		"before_cancel": [
			"upande_coffee.upande_coffee.doctype.outturn_statement.outturn_statement.before_cancel_check_holds",
			# a quality report never blocks cancelling the statement
			"upande_coffee.upande_coffee.doctype.coffee_quality_analysis.coffee_quality_analysis.statement_before_cancel",
		],
		"on_cancel": "upande_coffee.upande_coffee.doctype.outturn_statement.outturn_statement.on_cancel_reverse_milled_stock",
	},
	"Delivery Note": {
		"before_validate": "upande_coffee.selling_hooks.calculate_item_weights",
		"validate": [
			"upande_coffee.selling_hooks.validate_outturn_limits",
			"upande_coffee.api.contractapi.validate_contract_truck",
			# a note changed after approval was asked goes back to approval
			"upande_coffee.dispatch_approval.on_validate",
		],
		# coffee dispatch notes: approval before the truck leaves (Coffee Settings switch), then the truck details
		"before_submit": [
			"upande_coffee.dispatch_approval.gate",
			"upande_coffee.dispatch.require_truck",
		],
		# held estate lots: in-memory exit for rows outside the estate clean store (roses: no DB read)
		"on_submit": [
			"upande_coffee.api.contractapi.guard_held_lots",
			# email the note (Endebess-branded, PDF attached) to Coffee Settings → Dispatch Emails
			"upande_coffee.dispatch.email_on_submit",
		],
	},
	"Sales Invoice": {
		"before_validate": "upande_coffee.selling_hooks.calculate_item_weights",
		"validate": "upande_coffee.selling_hooks.validate_outturn_limits",
		"on_submit": "upande_coffee.api.contractapi.guard_held_lots",
	},
	"Stock Entry": {
		"on_submit": "upande_coffee.api.contractapi.guard_held_lots",
	},
	"Stock Reconciliation": {
		"before_validate": "upande_coffee.api.contractapi.guard_held_lots_count",
	},
	"Sales Order": {
		# Strict early-return in the hook for non-Endebess SOs — see
		# sync_endebess_service_items() in selling_hooks.py.
		"before_validate": "upande_coffee.selling_hooks.sync_endebess_service_items",
		# estate orders' outturn lots = the weighbridge's dry-mill lot list
		"on_change": "upande_coffee.weighbridge.lots.sync_lot_list",
	},
	# Pick List has no coffee hook — parchment intake runs through the
	# dedicated Coffee Intake doctype.
}

# Apps
# ------------------

# required_apps = []

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/upande_coffee/css/upande_coffee.css"
# app_include_js = "/assets/upande_coffee/js/upande_coffee.js"

# include js, css files in header of web template
# web_include_css = "/assets/upande_coffee/css/upande_coffee.css"
# web_include_js = "/assets/upande_coffee/js/upande_coffee.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "upande_coffee/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "upande_coffee/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "upande_coffee.utils.jinja_methods",
# 	"filters": "upande_coffee.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "upande_coffee.install.before_install"
# after_install = "upande_coffee.install.after_install"

# Uninstallation
# ------------

# before_uninstall = "upande_coffee.uninstall.before_uninstall"
# after_uninstall = "upande_coffee.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "upande_coffee.utils.before_app_install"
# after_app_install = "upande_coffee.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "upande_coffee.utils.before_app_uninstall"
# after_app_uninstall = "upande_coffee.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "upande_coffee.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "upande_coffee.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

scheduler_events = {
	# after the day's paying is done: post it out of the week's float
	# hourly: accrue each pay day, then one Payment Entry per payment, in batches
	# 19:00: the day's harvest, expected clean coffee and pay, emailed to Coffee Settings recipients
	"cron": {
		"15 * * * *": ["upande_coffee.api.payoutapi.post_daily"],
		"0 19 * * *": ["upande_coffee.api.dailyreport.send_daily_report"],
		# sun dryer: keep a reading for the charts and hours-over-limit
		"*/5 * * * *": ["upande_coffee.api.sundryerapi.poll"],
	},
}

# scheduler_events = {
# 	"all": [
# 		"upande_coffee.tasks.all"
# 	],
# 	"daily": [
# 		"upande_coffee.tasks.daily"
# 	],
# 	"hourly": [
# 		"upande_coffee.tasks.hourly"
# 	],
# 	"weekly": [
# 		"upande_coffee.tasks.weekly"
# 	],
# 	"monthly": [
# 		"upande_coffee.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "upande_coffee.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "upande_coffee.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "upande_coffee.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "upande_coffee.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["upande_coffee.utils.before_request"]
# after_request = ["upande_coffee.utils.after_request"]

# Job Events
# ----------
# before_job = ["upande_coffee.utils.before_job"]
# after_job = ["upande_coffee.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"upande_coffee.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

