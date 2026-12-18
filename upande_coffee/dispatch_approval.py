# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Approval of a coffee dispatch note before the truck leaves.

Management approves every coffee dispatch in three steps, in order: the Mill
Manager, the General Manager, the Director (roles set in Coffee Settings). Only
then can the note be submitted, which moves the coffee out of stock and sends the
dispatch email. A Mill Manager who asks for approval approves the Mill Manager step
in asking (they make the notes at the mill); otherwise the person who asked cannot
approve, and nobody approves two steps of the same round.

What was asked about is fingerprinted (rows, customer, truck). A note changed
after asking goes back to its maker automatically, so an approval never stands
for coffee or a truck nobody approved.

The gate is switched on in Coffee Settings ("Approve dispatch before the truck
leaves"); while it is off nothing is blocked, so a deploy never strands a truck
before the roles are given out. Only coffee dispatch notes are touched.
"""

import json

import frappe
from frappe import _
from frappe.utils import flt, get_url, now_datetime

from upande_coffee.dispatch import is_coffee_dispatch, missing_truck_details

APPROVED = "Approved"
SENT_BACK = "Sent Back"
# (state while waiting on this step, Coffee Settings field holding its role, default role, label)
STEPS = (
	("Pending Mill Manager", "approval_role_mill", "Mill Manager", "Mill Manager"),
	("Pending General Manager", "approval_role_gm", "General Manager Kaitet", "General Manager"),
	("Pending Director", "approval_role_director", "Executive Director Kaitet", "Director"),
)
PENDING = tuple(s[0] for s in STEPS)
# accounts that hold roles but are machines, never approvers
DEVICE_PREFIXES = ("weighbridge@",)


def enabled():
	return bool(frappe.db.get_single_value("Coffee Settings", "dispatch_approval_required"))


def steps():
	"""[(state, role, label)] in approval order, roles from Coffee Settings."""
	out = []
	for state, field, default, label in STEPS:
		role = frappe.db.get_single_value("Coffee Settings", field) if frappe.get_meta("Coffee Settings").has_field(field) else None
		out.append((state, role or default, label))
	return out


def fingerprint(doc):
	"""What the approvers approve: the coffee rows, the customer and the truck.
	Batches are left out (ERPNext may pick them on submit)."""
	rows = sorted(
		(r.get("custom_outturn_number") or "", r.get("item_code") or "", round(flt(r.get("qty")), 3),
			round(flt(r.get("custom_no_of_bags")), 3), round(flt(r.get("custom_no_of_pockets")), 3))
		for r in doc.get("items") or [])
	data = [rows, doc.get("customer") or "", (doc.get("vehicle_no") or "").strip().upper(),
		(doc.get("driver_name") or "").strip().upper()]
	# sha256_hash: the same value the live Server Script hotfix computes (sandbox has no hashlib)
	return frappe.utils.sha256_hash(json.dumps(data, sort_keys=True))[:20]


def approvers(role, exclude=()):
	"""Enabled people holding a role (no Administrator, Guest or device accounts)."""
	users = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent")
	out = []
	for u in sorted(set(users)):
		if u in ("Administrator", "Guest") or u in exclude or u.lower().startswith(DEVICE_PREFIXES):
			continue
		if frappe.db.get_value("User", u, "enabled"):
			out.append(u)
	return out


def _round(doc):
	"""Trail rows of the current round (from the last 'Asked')."""
	trail = list(doc.get("custom_dispatch_approvals") or [])
	start = max((i for i, r in enumerate(trail) if r.action == "Asked"), default=None)
	return [] if start is None else trail[start:]


def requester(doc):
	rnd = _round(doc)
	return rnd[0].user if rnd else None


def _step_of(state):
	for i, (st, role, label) in enumerate(steps()):
		if st == state:
			return i, role, label
	return None, None, None


def _row(r):
	return {"step": r.step, "action": r.action, "by": r.full_name or r.user, "user": r.user,
		"at": str(r.at or "")[:16], "note": r.note or ""}


def state_info(doc, user=None):
	"""The note's approval for the UI: state, trail, and what `user` may do."""
	user = user or frappe.session.user
	state = doc.get("custom_dispatch_approval") or ""
	coffee = is_coffee_dispatch(doc)
	i, role, label = _step_of(state)
	rnd = _round(doc)
	done_by = {r.user for r in rnd if r.action == "Approved"}
	can_approve = bool(coffee and doc.docstatus == 0 and role and role in frappe.get_roles(user)
		and user != requester(doc) and user not in done_by)
	return {
		"required": enabled() and coffee,
		"state": state,
		"waiting_on": label or "",
		"approved": state == APPROVED,
		"can_request": bool(coffee and doc.docstatus == 0 and state in ("", SENT_BACK)),
		"can_approve": can_approve,
		"trail": [_row(r) for r in doc.get("custom_dispatch_approvals") or []],
		# this round only (from the last "Asked"): what emails and the print show
		"round": [_row(r) for r in rnd],
		"steps": [label for _s, _r, label in steps()],
		"roles": [r for _s, r, _l in steps()],
	}


def _add(doc, step, action, note=None, user=None):
	user = user or frappe.session.user
	row = doc.append("custom_dispatch_approvals", {"step": step, "action": action, "user": user,
		"full_name": frappe.db.get_value("User", user, "full_name") or user, "at": now_datetime(), "note": note or ""})
	row.db_insert()
	return row


def _set_state(doc, state):
	doc.db_set("custom_dispatch_approval", state, update_modified=False)


# ── actions ─────────────────────────────────────────────────────────────────
def request(doc):
	"""The maker asks for approval: Pending Mill Manager, the step-1 approvers are emailed.
	A maker who holds the Mill Manager role approves that step in asking: it goes straight to the GM."""
	if not is_coffee_dispatch(doc):
		frappe.throw(_("{0} is not a coffee dispatch note.").format(doc.name))
	if doc.docstatus != 0:
		frappe.throw(_("{0} is already submitted.").format(doc.name))
	if (doc.get("custom_dispatch_approval") or "") not in ("", SENT_BACK):
		frappe.throw(_("{0} is already {1}.").format(doc.name, (doc.get("custom_dispatch_approval") or "").lower()))
	missing = missing_truck_details(doc)
	if missing:
		frappe.throw(_("Fill in {0} first: the approvers approve this truck.").format(", ".join(missing)))
	all_steps = steps()
	own_first = all_steps[0][1] in frappe.get_roles(frappe.session.user)
	for i, (_st, role, label) in enumerate(all_steps):
		if i == 0 and own_first:
			continue
		if not approvers(role, exclude=(frappe.session.user,)):
			frappe.throw(_("Nobody else holds the {0} role ({1}), so this note could never be approved. "
				"Give the role to the right person in the desk first.").format(label, role))
	_add(doc, _("Asked"), "Asked")
	doc.db_set("custom_approval_fingerprint", fingerprint(doc), update_modified=False)
	nxt = all_steps[0]
	if own_first:
		_add(doc, nxt[2], "Approved", _("Approved in asking (the maker is the {0}).").format(nxt[2]))
		nxt = all_steps[1]
	_set_state(doc, nxt[0])
	_notify_step(doc, nxt)
	return state_info(doc)


def approve(doc, note=None):
	user = frappe.session.user
	state = doc.get("custom_dispatch_approval") or ""
	i, role, label = _step_of(state)
	if i is None or doc.docstatus != 0:
		frappe.throw(_("{0} is not waiting for an approval.").format(doc.name))
	if role not in frappe.get_roles(user):
		frappe.throw(_("{0} waits for the {1} ({2} role).").format(doc.name, label, role))
	if user == requester(doc):
		frappe.throw(_("You asked for this approval: someone else approves it."))
	if user in {r.user for r in _round(doc) if r.action == "Approved"}:
		frappe.throw(_("You already approved {0} at an earlier step: the {1} is someone else.").format(doc.name, label))
	if doc.get("custom_approval_fingerprint") and doc.get("custom_approval_fingerprint") != fingerprint(doc):
		_changed(doc)
		frappe.throw(_("{0} changed after approval was asked: it went back to its maker.").format(doc.name))
	_add(doc, label, "Approved", note)
	all_steps = steps()
	if i + 1 < len(all_steps):
		nxt = all_steps[i + 1]
		_set_state(doc, nxt[0])
		_notify_step(doc, nxt)
	else:
		_set_state(doc, APPROVED)
		_notify_maker(doc, _("approved: submit it when the truck leaves"), None)
	return state_info(doc)


def send_back(doc, reason):
	reason = (reason or "").strip()
	if not reason:
		frappe.throw(_("Say why it goes back, so the maker knows what to fix."))
	state = doc.get("custom_dispatch_approval") or ""
	i, role, label = _step_of(state)
	if i is None and state != APPROVED:
		frappe.throw(_("{0} is not waiting for an approval.").format(doc.name))
	roles = frappe.get_roles(frappe.session.user)
	if state == APPROVED:
		# after the last step, any approver may still stop the truck
		if not any(r in roles for _s, r, _l in steps()):
			frappe.throw(_("Only an approver can send {0} back.").format(doc.name))
		label = _("Approver")
	elif role not in roles:
		frappe.throw(_("{0} waits for the {1} ({2} role).").format(doc.name, label, role))
	_add(doc, label, "Sent back", reason)
	_set_state(doc, SENT_BACK)
	_notify_maker(doc, _("sent back by {0}").format(frappe.db.get_value("User", frappe.session.user, "full_name")), reason)
	return state_info(doc)


def _changed(doc):
	_add(doc, _("Changed"), "Changed", _("The coffee, customer or truck changed after approval was asked: ask again."))
	_set_state(doc, SENT_BACK)


# ── hooks ───────────────────────────────────────────────────────────────────
def on_validate(doc, method=None):
	"""A note changed after approval was asked goes back to its maker."""
	if doc.docstatus != 0 or doc.is_new():
		return
	state = doc.get("custom_dispatch_approval") or ""
	if state not in PENDING + (APPROVED,):
		return
	if doc.get("custom_approval_fingerprint") and doc.get("custom_approval_fingerprint") != fingerprint(doc):
		doc.custom_dispatch_approval = SENT_BACK
		doc.append("custom_dispatch_approvals", {"step": _("Changed"), "action": "Changed", "user": frappe.session.user,
			"full_name": frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user,
			"at": now_datetime(), "note": _("The coffee, customer or truck changed after approval was asked: ask again.")})
		frappe.msgprint(_("{0} changed after approval was asked, so it goes back to approval.").format(doc.name),
			indicator="orange", alert=True)


def gate(doc, method=None):
	"""Delivery Note before_submit: no coffee leaves without the three approvals (when switched on)."""
	if not enabled() or not is_coffee_dispatch(doc):
		return
	state = doc.get("custom_dispatch_approval") or ""
	if state == APPROVED and doc.get("custom_approval_fingerprint") == fingerprint(doc):
		return
	where = state or _("not asked yet")
	frappe.throw(_("{0} needs approval by the {1} before the truck leaves (now: {2}).").format(
		doc.name, ", ".join(label for _s, _r, label in steps()), where), title=_("Dispatch not approved"))


# ── emails ──────────────────────────────────────────────────────────────────
def _summary(doc):
	kg = sum(flt(r.qty) for r in doc.items)
	return "{0}, {1} kg, {2}".format(doc.customer_name or doc.customer, frappe.utils.fmt_money(kg, precision=0),
		doc.get("vehicle_no") or "")


def _send(recipients, subject, doc, heading, note=None):
	if not recipients:
		return
	from upande_coffee.dispatch import DISPATCH_EMAIL_TEMPLATE, DISPATCH_PRINT_FORMAT, _sender, dispatch_email_context

	ctx = dispatch_email_context(doc)
	ctx.update({"approval_heading": heading, "approval_note": note, "approval_link": get_url("/coffee-dashboard?view=dispatch"),
		"approval": state_info(doc)})
	try:
		attach = [frappe.attach_print(doc.doctype, doc.name, print_format=DISPATCH_PRINT_FORMAT, file_name=doc.name)]
	except Exception:
		attach = []
	frappe.sendmail(recipients=recipients, sender=_sender(), subject=subject,
		message=frappe.render_template(DISPATCH_EMAIL_TEMPLATE, ctx), attachments=attach,
		reference_doctype=doc.doctype, reference_name=doc.name)


def _notify_step(doc, step):
	state, role, label = step
	to = approvers(role, exclude=(requester(doc),))
	_send(to, _("Coffee dispatch {0} awaits your approval ({1}): {2}").format(doc.name, label, _summary(doc)), doc,
		_("Waiting on you as {0}").format(label))


def _notify_maker(doc, what, note):
	who = requester(doc) or doc.owner
	_send([who], _("Coffee dispatch {0} {1}").format(doc.name, what), doc, _("Dispatch note {0}").format(what), note)


def pending_for(user=None):
	"""Draft coffee notes waiting on a step this user can approve now."""
	user = user or frappe.session.user
	roles = set(frappe.get_roles(user))
	out = []
	for state, role, label in steps():
		if role not in roles:
			continue
		for name in frappe.get_all("Delivery Note", filters={"docstatus": 0, "custom_dispatch_approval": state}, pluck="name"):
			doc = frappe.get_doc("Delivery Note", name)
			if state_info(doc, user)["can_approve"]:
				out.append(name)
	return out
