# Coffee Dispatch Approval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A coffee dispatch note can only be submitted after the Mill Manager, the General Manager and the Director approve it, in that order.

**Architecture:** The rules live in `upande_coffee/dispatch_approval.py` (state machine, fingerprint, gate, emails), wired by doc_events on Delivery Note. Whitelisted actions go in `api/dispatchapi.py`. The UI is in the dashboard's Dispatch view/popup and in `public/js/delivery_note.js`.

**Tech Stack:** Frappe/ERPNext v16, vanilla JS in `www/coffee-dashboard.html`, Jinja print format.

**Spec:** `docs/superpowers/specs/2026-12-18-coffee-dispatch-approval-design.md`

## Global Constraints

- Commits are credited to ghost-mann only, with no Claude co-author line.
- Coffee dispatch notes only (`dispatch.is_coffee_dispatch`). Non-coffee notes, charges notes and returns are untouched.
- The gate is OFF until Coffee Settings → "Approve dispatch before the truck leaves" is ticked. Live has nobody holding Mill Manager yet: switching it on at deploy would stop every truck.
- The step roles come from Coffee Settings (defaults: Mill Manager, General Manager Kaitet, Executive Director Kaitet).
- The maker can't approve. One user can't approve two steps of the same round.

## Review Focus

1. A note changed after an approval (qty, row, customer, truck) → automatically Sent Back. A plain re-save keeps the approval.
2. The Estate Sales truck flow (contractapi) and the journey submit go through the same gate.
3. A user holding both the GM and Director roles approves step 2 → can't approve step 3.
4. Gate switched off → everything behaves exactly as today.
5. Role holders who are disabled users, Administrator or the weighbridge device account → never emailed.

---

### Task 1: Rules + data
Files:
- `upande_coffee/dispatch_approval.py`
- the child doctype `coffee_dispatch_approval`
- custom fields `custom_dispatch_approval` / `custom_dispatch_approvals` / `custom_approval_fingerprint` (no_copy)
- the Coffee Settings fields `dispatch_approval_required`, `approval_role_mill`, `approval_role_gm`, `approval_role_director`
- hooks: DN validate → `dispatch_approval.on_validate`; before_submit → `dispatch_approval.gate`, placed first

API:
- `steps() -> list[(state, role, label)]`
- `fingerprint(doc) -> str`
- `request(doc)`
- `approve(doc, note=None)`
- `send_back(doc, reason)`
- `state_info(doc, user) -> dict`
- `pending_for(user) -> list[name]`

Tests (`tests/test_dispatch_approval.py`): the gate, the order, separation, reset on change, send back, gate off, and the email recipients.

### Task 2: API, journey, print, email
- `dispatchapi`: `request_approval`, `approve_note`, `send_back_note`, `my_approvals`.
- `get_board` and `get_note` carry `approval`.
- `journeyapi.submit_note` goes through the gate as is, and its button label follows the state.
- The print sign-off adds a Director row and shows each approver's name and time.
- The dispatch email lists the approvals.

### Task 3: UI
- Dispatch view: an "Awaiting your approval" card and an Approval column.
- Popup footer: Ask for approval / Approve / Send back, with the trail shown.
- Desk: the same buttons on the form, plus an intro line with the state.

Verify on the bench as the maker, the Mill Manager, the GM and the Director (four users). Take screenshots.
