# Coffee dispatch approval before the truck leaves: design

Date: 2026-12-18 · App: upande_coffee · Site: kaitet-group.upande.com (v16)

## Intent

Management wants to approve every coffee dispatch before the truck leaves the Endebess mill. Today
one person (James Guchu) makes and submits each dispatch note; submitting moves the coffee out of
stock and emails the 7 recipients. The paper note carries hand signatures, but the ERP does not
know who approved. This adds a three-step approval inside the ERP — Mill Manager → General Manager
→ Director — that must be complete before a coffee dispatch note can be submitted.

## Goals

- A coffee dispatch note cannot be submitted until the Mill Manager, the General Manager and the
  Director have approved it, in that order.
- Each approval records who and when; the note shows the trail; the print format shows the
  approvers' names on the sign-off lines.
- The next approver hears about it at once (email with the note attached and a link), so the truck
  does not wait on someone who does not know.
- Approvers act from the dashboard's Dispatch view ("Awaiting your approval") or the desk form.
- An approver can send the note back with a reason; the maker fixes it and asks again.

## Non-goals

- No ERPNext Workflow on Delivery Note (rejected: it would cover every Delivery Note on the site,
  including Karen Roses packhouse and livestock notes).
- No change to non-coffee Delivery Notes, charges notes (no stock) or returns.
- No approval for anything else (bookings, outturns, invoices).
- No phone-app screens in this pass.

## Anti-goals

- Holding up any non-coffee Delivery Note.
- Coffee leaving stock without all three approvals (including via the desk Submit button, the
  REST API, or the journey's submit button).
- An approval that still stands after the note was changed underneath it.

## Approaches

1. ERPNext Workflow on Delivery Note with coffee-only conditions: rejected by the user. It touches every
   Delivery Note form on a site shared with other businesses, and its hooks.
2. **Coffee-only approval in upande_coffee (chosen by the user).** Custom fields + server-side gate in
   before_submit, actions in the dashboard and desk, emails per step.

## Decisions taken with the user

- Approval happens before the truck leaves (a gate, not a record afterwards).
- Approvers in order: Mill Manager → General Manager → Director.
- Built in the app, coffee dispatch notes only.

## Design

### Who is a coffee dispatch note

`upande_coffee.dispatch.is_coffee_dispatch(doc)`: the existing rule (non-return, a stock row tied to an
outturn). Outgrower and estate coffee notes both count. Charges notes do not.

### Roles (Role records; assignment is the user's, in the desk)

| Step | Role | Who holds it on live now |
|---|---|---|
| 1 | Mill Manager | nobody (only the weighbridge device account): the user gives it to the right person |
| 2 | General Manager Kaitet | Elvis Koskei (also Richard Collins, Paul Kiarie, Reuben Bundotich) |
| 3 | Executive Director Kaitet | Peter Kotut (also Tess, Upande) |

Step roles live in Coffee Settings (three Link → Role fields, defaulting to the above), so a different role
can be used without a code change.

### Data (custom fields on Delivery Note, via custom_fields.py, coffee-only depends_on)

- `custom_dispatch_approval` Select: `""` (not asked) / Pending Mill Manager / Pending General Manager /
  Pending Director / Approved / Sent Back. Read only, in list view.
- `custom_dispatch_approvals` Table → new child "Coffee Dispatch Approval" (step, role, user, full_name,
  action Approved / Sent back, at Datetime, note Small Text). The trail; read only.
- `custom_approval_fingerprint` Data, hidden: a hash of what was approved (rows: outturn, item, batch,
  qty, bags, pockets; customer; vehicle_no; driver_name). Taken when the first approval is given.

### Flow

- **Ask for approval** (maker, any user with write on the note): the note is saved, its truck details are
  complete (same check as `require_truck`), and the state is ""/Sent Back → Pending Mill Manager. Emails
  the step-1 role holders.
- **Approve** (holder of the step's role): the state moves to the next step; the trail gets a row; the next
  step's holders are emailed. After step 3 → Approved, and the maker is emailed "approved: you can
  submit when the truck leaves".
- **Send back** (holder of the current step's role, reason required): state → Sent Back, the trail gets a
  row, the maker is emailed the reason. The approvals given so far stay in the trail but no longer count.
- **Separation:** the maker (whoever asked for approval) cannot approve any step; one person cannot approve two steps of the
  same round (Peter Kotut also holds General Manager, for example).
- **Changes reset it:** on validate, if the state is Pending*/Approved and the fingerprint of the saved note
  differs from the approved one → state Sent Back with an automatic trail row "changed after approval:
  ask again". Saving without changes keeps it.
- **Submit gate:** `before_submit`: a coffee dispatch note whose state is not Approved (or whose fingerprint
  changed) is refused: "Needs approval by the Mill Manager, General Manager and Director before the
  truck leaves (now: Pending General Manager)". Runs before the existing require_truck and email hooks.
- **Who submits:** unchanged. The maker submits when the truck actually leaves; the approval does not
  auto-submit (loading may finish after the Director approves).
- **Cancel / amend:** an amended note starts with no approval (no_copy on the fields).
- **Go-live:** notes still in draft at deploy have state "" and must go through approval. Submitted
  notes are untouched.

### API (`api/dispatchapi.py`, whitelisted POST)

`request_approval(name)`, `approve(name, note=None)`, `send_back(name, reason)`, and `my_approvals()` (notes
waiting on a step whose role the session user holds, excluding notes they made or already approved).
The existing `get_board` / `get_note` carry `approval` (state, trail, can_approve, can_request).

### UI

- **Dashboard Dispatch view:** an "Awaiting your approval" card above the notes table when `my_approvals`
  is non-empty (note, customer, kg, truck, asked by, step; Open, Approve, Send back). The notes table gets an
  Approval column (chip by state).
- **Dispatch popup:** footer shows the state and the next action. The maker sees "Ask for approval" (instead
  of Submit) until Approved, then "Submit: truck leaving". An approver sees Approve / Send back. The trail is
  listed under the truck details.
- **Desk form:** the repointed client script is replaced by app code (`public/js/delivery_note.js`): an
  intro line with the state; buttons Ask for approval / Approve / Send back; Submit stays ERPNext's own (the
  server gate refuses it).
- **Journey:** its submit-note button goes through the same gate; the button reads "Ask for approval" while
  not approved.
- **Print format:** the sign-off rows Mill Manager / General Manager / Director show the approver's name and
  approval time when approved (the "Director" row is added; the paper order is kept: Driver → Loading
  Supervisor → QC → Mill Manager → General Manager → Director).
- **Dispatch email on submit:** lists the three approvals.

### Emails

From the existing dispatch sender ("Kaitet Limited", default outgoing account). Subject
"Coffee dispatch {note} awaits your approval: {customer}, {kg} kg, {vehicle}"; the note PDF is attached;
a link opens /coffee-dashboard?view=dispatch. Recipients = enabled users holding the step's role (the
Administrator and device accounts are excluded), minus the maker.

## Tests

- The gate: a coffee note can't be submitted until Approved; non-coffee and charges notes submit freely.
- The order: Approve at step 2 by a GM while the state is Pending Mill Manager is refused.
- Separation: the maker can't approve; the same user can't approve two steps.
- A change after approval resets it; a plain re-save doesn't.
- Send back needs a reason and returns the note to the maker; asking again restarts at step 1.
- Emails are queued to the right role holders at each step (the maker and device accounts excluded).
- my_approvals shows only the notes the user may approve now.

## Builder's calls (for the user to check)

- **Switch:** Coffee Settings → "Approve dispatch before the truck leaves" (Check, default off). Nobody holds
  Mill Manager on live yet, so the gate starts off; the user ticks it after giving out the roles. While it is
  off nothing changes; a note already Approved stays approved.
- **Maker = whoever asked for approval** in this round (recorded on the trail), and they can't approve. If a step
  has no other enabled holder, "Ask for approval" refuses and names the role, so no note is stuck.
- **Deploy step:** disable the live Client Script "Coffee Dispatch - Delivery Note (hotfix)"; its buttons and
  print default move into public/js/delivery_note.js. The list script stays or goes, as it's harmless.

- The maker submits when the truck leaves; the final approval does not submit.
- Any change to rows, quantities, customer or truck after approval sends it back automatically.
- Approvers are everyone holding the step's role (GM: 4 people hold General Manager Kaitet today).
- The step roles can be changed in Coffee Settings.

## Left to the builder

Field order, the fingerprint method, query details, CSS and the exact wording of the emails.
