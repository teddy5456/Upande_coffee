# Weighbridge Movements, Pickup Link and Auto-Allocation — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The weighbridge operator names the pickup / bin / outgrower booking at weigh time; the ERP allocates and posts the stock itself; the supervisor gets a Bin Movements report and a weekly kg-per-debe-per-block view.

**Architecture:** upande_sensors stays crop-agnostic: it gains a `link_kind` per load type, a `links` JSON on tickets, an `extras` hook in the pull and an auto-allocate hook after a ticket insert. upande_coffee implements those hooks (open pickups, bins, bookings; auto-allocation through the existing `HANDLERS`; downstream auto-submit) and adds two reports. The PC app caches the extras, shows pickers and before/after figures, and sends `links` with each ticket.

**Tech Stack:** Frappe v16 / ERPNext (Python, IntegrationTestCase), PC app Python 3.12 + SQLite + vanilla JS UI (pytest), Expo app (jest).

**Spec:** `docs/superpowers/specs/2026-12-09-weighbridge-movements-pickups-design.md` (upande_coffee). Plain-language version for the team: https://claude.ai/artifact/KYJu3hwb9KJvVfB6dVksSo

## Repos and branches

| Repo | Path | Branch | Credit |
| --- | --- | --- | --- |
| upande_sensors | `~/frappe-v16-bench/apps/upande_sensors` | `austin` (merge to `main` at the end, as before) | ghost-mann, no Claude lines |
| upande_coffee | `~/frappe-v16-bench/apps/upande_coffee` | new `weighbridge-movements` from `post-harvest` | ghost-mann, no Claude lines |
| PC app | `~/vscodeProjects/upande-weights-scales` | `master` | ghost-mann, no Claude lines |
| Coffee phone app | `~/vscodeProjects/upande-coffee-mobile` | `master` | ghost-mann, no Claude lines |

Commit locally only; ask the user before pushing any repo. Test site: `webstore.localhost` (has live post-harvest data, simulator scale KWB). Frappe tests: `bench --site webstore.localhost run-tests --module <dotted.module>`. PC tests: `cd ~/vscodeProjects/upande-weights-scales && python -m pytest -q`. Phone: `npx jest`.

## Global Constraints

- Stock moves only through existing documents (Harvest Pickup, Drying Assignment, Coffee Intake); the one new posting is the Bin → bin Material Transfer.
- upande_sensors code must not mention coffee, pickups or bins; everything coffee-specific comes through hooks.
- Auto-allocation runs as `Administrator` and sets `auto_allocated = 1` on the allocation.
- Estate bins → dry mill: the week's internal Sales Order is auto-created on the first trip of the week (Monday–Sunday of the ticket's `posting_date`), later trips that week join it.
- Outgrowers: the office books the Sales Order first; the PC lists that outgrower's booked SOs with no Coffee Intake yet.
- Tables → bins: never auto-allocated; the office picks the Drying Assignment; the DA submits itself once every coffee type loaded on it has a removal row.
- One bin per Tables → bins trip.
- Pickup match window = the existing rule: pickup `date` between ticket `posting_date − 1` and `posting_date`.
- Tractor plate matching ignores spaces and case (reuse `norm_vehicle` / `_norm_vehicle`).
- Tractor is required on the phone app only, not in the ERP.
- Extras pull interval on the PC: 120 s. Normal pull stays 900 s.
- PC app version after this work: `1.2.0`.

### Portability (user, 2026-12-09)

Weights & Scales runs on every farm's weighbridge, for every crop. Every new behaviour is a setting and is OFF until switched on:
- **Per scale** (Weighing Scale row): `trip_links` Check, default 0. Off → the pull sends no `extras`, the PC shows no pickers, tickets carry no `links`, nothing auto-allocates for that scale. ECE (Endebess) is switched on at go-live, not by code.
- **Per load type**: `link_kind` (`""` = none) and `link_label` (Data; what the operator is asked for, e.g. "Pickup", "Bin", "Booking"). Blank label → generic default by kind: `pickup`→"Record", `bin`→"Location", `bin_pair`→"From / to location", `booking`→"Booking".
- The PC app and upande_sensors never use coffee words (pickup, bin, debe, outturn). Extras use generic shapes; the coffee hook fills them (Task 3). On screen, the count unit comes from the record (`count_label`, e.g. "debes").
- Print layout: global defaults (Sensor Settings) with per-scale overrides `print_logo`, `print_company_name`, `print_company_details` on the Weighing Scale row (blank = global).

### Must not break (user, 2026-12-09)

- A PC on 1.2.0 against an ERP without these fields (no `extras`, no `link_kind`) weighs and syncs exactly as 1.1.x.
- A PC on 1.1.x against the new ERP works unchanged (`links` optional; unknown pull keys ignored).
- Extras that fail to load, are empty or stale never block a weighing: every picker has **Not in the list** → `links = {}` → the ticket goes to the office as today.
- Unknown `link_kind` values are treated as none (PC and ERP).
- In the ERP, an exception in a `weighbridge_pull_extras` hook is logged and that hook's keys are left out; `pull` still answers. An exception in `weighbridge_auto_allocate` never fails `push` (job runs after commit, its own error handling, Task 6).
- Each of these has a test in the owning task.

## Review Focus

1. **Ticket arrives twice** (outbox retry after a timeout): `_same_ticket_or_clash` returns `exists`; auto-allocate must not run a second time or create a second allocation → test in Task 6.
2. **Auto-allocation fails half-way** (e.g. intake submit throws on a bin with no stock): nothing posted, ticket stays `To Allocate` with `allocation_flag` starting `To check:` → test in Task 6.
3. **Pickup offered on the PC but weighed by another ticket meanwhile** (two trucks, offline PC): second auto-allocation fails cleanly to "To check" → test in Task 6.
4. **First trip of a new week and two tickets in the same push**: only one estate SO for the week → test in Task 4.
5. **Cancelling an auto-allocated intake trip**: cancels the submitted Coffee Intake (reverses stock) and leaves the ticket `To Allocate` → test in Task 5.

---

### Task 1: Sensors — `link_kind`, ticket `links`, extras hook, auto-allocate hook

**Files:**
- Modify: `upande_sensors/upande_sensors/doctype/weighing_load_type/weighing_load_type.json` (new Select `link_kind`, options `\npickup\nbin\nbin_pair\nbooking`, and Data `link_label`, after `allocation_handler`)
- Modify: Weighing Scale child doctype json (`trip_links` Check default 0; `print_logo` Attach Image; `print_company_name` Data; `print_company_details` Small Text — in a "Trip links & print" section)
- Modify: Weighbridge Ticket doctype json (new JSON field `links`, read-only, after `extra`)
- Modify: `upande_sensors/upande_sensors/api/weighbridge.py` (`pull`, `_apply_ticket`, new `pull_extras`, new `_after_ticket_insert`)
- Modify: `upande_sensors/upande_sensors/hooks.py` (declare empty `weighbridge_pull_extras = []`, `weighbridge_auto_allocate = []`)
- Test: `upande_sensors/upande_sensors/api/test_weighbridge.py`

**Interfaces:**
- Produces: hook `weighbridge_pull_extras` = list of dotted paths, each `fn(bridge: frappe._dict) -> dict`; results merged into `pull()["extras"]` (later keys win).
- Produces: `@frappe.whitelist() pull_extras(weighbridge: str) -> {"extras": dict, "server_time": str}` (device-user check via `_device_bridge`).
- Produces: hook `weighbridge_auto_allocate` = list of dotted paths, each `fn(ticket_name: str) -> None`; called after a NEW ticket insert when `allocation_status == "To Allocate"` and `links` is non-empty, via `frappe.enqueue(path, ticket_name=..., enqueue_after_commit=True, now=frappe.flags.in_test)`. Not called on `exists`.
- Produces: `pull()["load_types"][i]["link_kind"]` and `["link_label"]` (str; label defaulted by kind); `pull()["weighbridge"]["trip_links"]` (0/1); `pull()["extras"]` only when `trip_links` = 1 (else `{}`); `pull_extras` returns `{"extras": {}}` when off; ticket field `links` (dict or None), ignored (stored as None) when the scale's `trip_links` = 0.
- Produces: `wc.print_layout(bridge=None)` — scale overrides win over globals for logo/company name/details; `pull()["print_layout"] = wc.print_layout(bridge)`.

- [ ] **Step 1: Write failing tests** in `test_weighbridge.py`:
  - `test_pull_carries_link_kind_and_extras`: set a load type's `link_kind="bin"`; patch `frappe.get_hooks` for `weighbridge_pull_extras` to a test function returning `{"bins": [1]}`; assert `pull(...)["load_types"][..]["link_kind"] == "bin"` and `pull(...)["extras"] == {"bins": [1]}`.
  - `test_ticket_links_stored_and_capped`: push a ticket with `links={"bin": "BIN 1 - KL"}` → stored dict equal; push one whose `json.dumps(links)` > 2000 chars → result status `error`, message contains `links`.
  - `test_auto_allocate_hook_called_once`: hook records calls; push the same ticket twice → recorded `[ticket_no]` exactly once; a ticket without `links` → not called.
  - `test_trip_links_off_by_default`: a new scale row has `trip_links == 0`; its pull has `extras == {}`; a ticket pushed with links stores `links` None and the hook is not called.
  - `test_failing_extras_hook_does_not_break_pull`: hook raises → `pull` returns, other hooks' keys present, an Error Log row is written.
  - `test_unknown_link_kind_sent_as_blank` (set `link_kind` via db to `"zzz"` → pull sends `""`).
  - `test_print_layout_scale_override`: global logo A, scale logo B → `print_layout(bridge)["logo"]` is B's data URI; blank scale value → global.
- [ ] **Step 2: Run** `bench --site webstore.localhost run-tests --module upande_sensors.api.test_weighbridge` — expect the 3 new tests to FAIL.
- [ ] **Step 3: Implement.** `_apply_ticket`: accept `d.get("links")` only if a dict with str keys, max 2000 chars JSON, else raise `ValueError("links must be a small JSON object")`; store on the ticket; after `ticket.insert` call `_after_ticket_insert(ticket)`. `pull` adds `"link_kind"` to the load-type keys and `"extras": _extras(bridge)`. Add `link_kind` to `wc.load_type` output if `weighing_config` filters columns.
- [ ] **Step 4: Run** the module — all tests PASS (old ones too).
- [ ] **Step 5: Commit** `feat(weighbridge): link kinds, ticket links, pull extras and auto-allocate hooks`.

---

### Task 2: Coffee setup — settings fields, load types, Bin → bin handler slot

**Files:**
- Modify: `upande_coffee/upande_coffee/doctype/coffee_settings/coffee_settings.json` (Weighbridge tab: `estate_customer` Link Customer, `estate_order_item` Link Item)
- Modify: `upande_coffee/upande_coffee/doctype/coffee_weighbridge_allocation/coffee_weighbridge_allocation.json` (`auto_allocated` Check, read-only; `to_warehouse` Link Warehouse for Bin → bin; `stock_entry` Link Stock Entry)
- Modify: `upande_coffee/weighbridge/setup.py` (`LOAD_TYPES` gains link kind; new row `("Bin → bin", "Incoming", "", "Coffee Bin Transfer", 0, 0)` with colour `#8a6437`; `ensure_custom_fields` adds Sales Order `custom_estate_week` Data, read-only, no copy)
- Modify: `upande_coffee/hooks.py` (`weighbridge_allocation_handlers` += `"Coffee Bin Transfer"`; `weighbridge_pull_extras = ["upande_coffee.weighbridge.extras.pull_extras"]`; `weighbridge_auto_allocate = ["upande_coffee.weighbridge.auto.auto_allocate"]`)
- Test: `upande_coffee/weighbridge/test_weighbridge_allocation.py`

**Interfaces:**
- Produces: link kinds per seeded load type — `Cherry → wet mill`/`Cherry → drying tables` → `pickup`; `Tables → storage bins` → `bin`; `Bins → dry mill` → `bin`; `Bin → bin` → `bin_pair`; `Outgrower parchment in` → `booking`; `Clean coffee out` → `""`.
- Produces: `link_kind` and `link_label` ("Pickup", "Bin", "From / to bin", "Outgrower booking") are set on seeded rows only when blank (a site's own choice is kept). `trip_links` on scales is never set by code.

- [ ] **Step 1: Failing tests** `test_link_kinds_seeded_and_bin_to_bin_added` (after `ensure_load_types()`, every seeded row in `Sensor Settings.load_types` has the link kind above and `Bin → bin` exists with handler `Coffee Bin Transfer`) and `test_site_link_kind_kept` (set `Bins → dry mill` to `"pickup"`, re-run `ensure_load_types()`, still `"pickup"`).
- [ ] **Step 2: Run** module `upande_coffee.weighbridge.test_weighbridge_allocation` — FAIL.
- [ ] **Step 3: Implement** the json + setup changes; `bench --site webstore.localhost migrate`.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(weighbridge): link kinds on coffee load types, Bin → bin, estate order settings`.

---

### Task 3: Coffee pull extras — open pickups, bins, bookings

**Files:**
- Create: `upande_coffee/weighbridge/extras.py`
- Test: `upande_coffee/weighbridge/test_weighbridge_extras.py`

**Interfaces:**
- Consumes: `handlers.OPEN_PICKUP_STATES`, `post_harvest.bins.bin_rows/held_kg`, `parchment.type_items`.
- Produces: `pull_extras(bridge) -> {"records": list, "locations": list, "bookings": list, "as_of": str}` — generic shapes the PC understands (no coffee words in keys):
  - record (an open Harvest Pickup) = `{"name", "date", "vehicle" (tractor Asset.asset_name, stripped, upper, "" when none), "vehicle_key" (vehicle without spaces), "count" (total_buckets), "count_label": "debes", "lines": ["Blocks 4, 7"], "parts": [{"label": block, "count": buckets}]}` — pickups with `docstatus 0`, state in `OPEN_PICKUP_STATES`, no `weighbridge_ticket`, `date >= today − 1`;
  - location (a bin) = `{"name": warehouse, "label": warehouse, "kind": parchment_type, "capacity_kg", "held_kg", "active"}` from `bin_rows(active_only=False)`;
  - booking = `{"name": sales_order, "party": customer, "label": outturn, "date"}` — submitted Sales Orders whose customer is not internal, `custom_outturn_number` set, `transaction_date >= today − 30`, and no Coffee Intake with `docstatus < 2` on them.
- Returns `{}` for scales whose crops don't include the coffee crop (`setup.CROP`), so other farms' scales get nothing from coffee.

- [ ] **Step 1: Failing tests:** `test_open_pickup_listed_with_vehicle_key` (pickup with tractor Asset named `" KTCB 485H"` → `vehicle_key == "KTCB485H"`, `count_label == "debes"`, parts listed); `test_non_coffee_scale_gets_nothing`; `test_weighed_pickup_not_listed`; `test_bins_report_held_kg`; `test_booking_listed_until_intake_exists`.
- [ ] **Step 2: Run** `--module upande_coffee.weighbridge.test_weighbridge_extras` — FAIL.
- [ ] **Step 3: Implement** with one `frappe.get_all` per list (no per-row queries except `held_kg` per bin; bins ≤ ~10).
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(weighbridge): coffee extras for the PC (pickups, bins, bookings)`.

---

### Task 4: Weekly estate Sales Order

**Files:**
- Create: `upande_coffee/weighbridge/estate_order.py`
- Test: `upande_coffee/weighbridge/test_weighbridge_extras.py` (same test module)

**Interfaces:**
- Produces: `week_order(posting_date) -> str` — returns the Sales Order name for the ISO week of `posting_date`, keyed by `custom_estate_week = "YYYY-Www"`. Creates and submits it when missing: customer `Coffee Settings.estate_customer`, company from the customer's `represents_company`, item `estate_order_item` qty 1 rate 0 into `milled_store_warehouse`, `transaction_date = delivery_date = posting_date`; outturn number and harvest date come from the existing selling hooks on save. Locks with `frappe.db.sql("select name from tabCustomer where name=%s for update", estate_customer)` before the lookup so two tickets in one push make one order.
- Throws `frappe.ValidationError("Set Estate Customer and Estate Order Item in Coffee Settings → Weighbridge")` when unset.

- [ ] **Step 1: Failing tests:** `test_week_order_created_once_per_week` (two calls same week → same name; one call next week → different name, both `custom_outturn_number` set); `test_week_order_needs_settings`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.** If the SO needs fields the selling hooks demand, copy them from `test_internal_intake_creates_draft_coffee_intake`'s SO.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** `feat(weighbridge): one estate sales order per week for bins → dry mill`.

---

### Task 5: Handlers — downstream auto-submit, DA self-submit, Bin → bin

**Files:**
- Modify: `upande_coffee/weighbridge/handlers.py` (`_Intake.on_submit/on_cancel`, `DryingRemoval.on_submit/on_cancel`, new `BinTransfer`, `HANDLERS`, `ROW_TOTAL_HANDLERS`)
- Test: `upande_coffee/weighbridge/test_weighbridge_allocation.py`

**Interfaces:**
- Produces: `_Intake.on_submit(alloc)` inserts the Coffee Intake and, when `alloc.auto_allocated`, submits it. `_Intake.on_cancel` cancels a submitted intake (`intake.cancel()`) before deleting it; a draft is deleted as now.
- Produces: `DryingRemoval.on_submit(alloc)` — after saving removals, if every parchment type in `da.loaded_by_item()` has a `type_removals` row, set `drying_status = "Completed"`, `completed_drying = 1` and `da.submit()` (ignore permissions). `on_cancel` refuses as now when the DA is submitted.
- Produces: `class BinTransfer` with `validate(alloc, ticket)` (needs `rows[0].warehouse` = from bin, `alloc.to_warehouse`, `rows[0].parchment_type`; runs `bins.check_targets({(item, to_warehouse): kg})`; `allocated_kg = net`), `on_submit` (Material Transfer Stock Entry, item `parchment.item_for(row.parchment_type)`, qty = kg, from → to, submitted; `alloc.db_set("stock_entry", se.name)`), `on_cancel` (cancel the entry). Register `"Coffee Bin Transfer": BinTransfer` and add it to `ROW_TOTAL_HANDLERS`.

- [ ] **Step 1: Failing tests:**
  - `test_auto_allocated_internal_intake_is_submitted` (as the existing internal test but `auto_allocated=1` → intake `docstatus == 1`; `d.cancel()` → intake cancelled/removed and stock back — assert `Bin.actual_qty` of BIN 1 equals its value before).
  - `test_office_internal_intake_stays_draft` (existing behaviour kept when `auto_allocated=0`).
  - `test_drying_removal_submits_da_when_all_types_off` (DA with one type on its tables → after allocation submit, `da.docstatus == 1`; with two types and only one removed → stays 0).
  - `test_bin_transfer_moves_stock_and_cancel_reverses`.
  - `test_bin_transfer_refuses_wrong_type_bin`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the whole module — PASS (existing tests included).
- [ ] **Step 5: Commit** `feat(weighbridge): auto-submit intakes, close finished drying assignments, bin to bin transfers`.

---

### Task 6: Auto-allocation

**Files:**
- Create: `upande_coffee/weighbridge/auto.py`
- Test: `upande_coffee/weighbridge/test_weighbridge_auto.py`

**Interfaces:**
- Consumes: Task 1 hook signature, Task 3 shapes (PC sends `links` built from them), Task 4 `week_order`, Task 5 handlers, `handlers.propose_cherry_split` logic (call the split body without `_check_allocator`: extract `_split_rows(net, pickups) -> list[dict]` and have `propose_cherry_split` use it).
- Produces: `auto_allocate(ticket_name: str) -> None`. `links` contract per handler:
  The PC sends generic keys: `{"records": [names]}`, `{"location": name}`, `{"location": from, "to_location": to}`, `{"booking": name}`.
  - Cherry: `{"records": [pickup names]}` → rows from `_split_rows`.
  - Internal intake: `{"location": bin}` → one row `{parchment_type: bin's type item, qty_kg: net, bags: ticket.bags, warehouse: bin}`, `sales_order = week_order(ticket.posting_date)`.
  - Outgrower: `{"booking": sales_order}` → one row `{parchment_type: ticket.item or Coffee Settings parchment_item, qty_kg: net, bags: ticket.bags}`.
  - Bin → bin: `{"location": from, "to_location": to}`.
  - Drying removal: returns without doing anything (office step); `links["location"]` is used only by the office form pre-fill (Step 3 below).
- Behaviour: runs under `frappe.set_user("Administrator")` (restore the previous user in `finally`); inside a savepoint; on any exception rolls back to the savepoint and sets the ticket `allocation_flag = "To check: " + message[:120]` via `frappe.db.set_value` (status stays `To Allocate`) and adds an `_erp_event`-style "AUTO_FAILED" event; skips when the ticket is not `Valid` / `To Allocate` or an allocation already exists.
- Produces: office pre-fill — `coffee_weighbridge_allocation.js` `ticket` change: when the ticket has `links.location` and handler `Coffee Drying Removal`, add one row with `warehouse = links.location`, `qty_kg = net_kg`.

- [ ] **Step 1: Failing tests** (push tickets with `links` through `wb.push`, hook runs now in tests):
  - `test_cherry_ticket_auto_allocated_to_pickups` (pickup → Weighed, allocation `auto_allocated == 1`, owner Administrator).
  - `test_bins_to_dry_mill_auto_posts_on_week_order`.
  - `test_outgrower_booking_auto_posts_intake`.
  - `test_bin_to_bin_auto_transfers`.
  - `test_tables_to_bins_left_for_office` (no allocation, status `To Allocate`, no flag).
  - Review Focus 1: `test_resent_ticket_not_allocated_twice`.
  - Review Focus 2: `test_failure_rolls_back_and_flags` (bins → dry mill from an empty bin → no intake, no SO stock, flag starts `To check:`).
  - Review Focus 3: `test_pickup_already_weighed_goes_to_check`.
  - Review Focus 4: `test_two_tickets_same_push_share_week_order`.
- [ ] **Step 2: Run** `--module upande_coffee.weighbridge.test_weighbridge_auto` — FAIL.
- [ ] **Step 3: Implement** `auto.py`, the `_split_rows` extraction, and the JS pre-fill.
- [ ] **Step 4: Run** auto + allocation modules — PASS.
- [ ] **Step 5: Commit** `feat(weighbridge): allocate linked tickets automatically, failures go to the office with a reason`.

---

### Task 7: Reports — Bin Movements and Kg per Debe by Block

**Files:**
- Create: `upande_coffee/upande_coffee/report/bin_movements/` (`bin_movements.json`, `.py`, `.js`) — Script Report, standard, module Upande Coffee, roles Coffee Harvest Manager, Coffee Receiver, Weighbridge Supervisor, System Manager
- Create: `upande_coffee/upande_coffee/report/kg_per_debe_by_block/` (same shape)
- Modify: `upande_coffee/fixtures/custom_html_block.json` (Coffee Navigation: two tiles, "Bin Movements", "Kg per Debe")
- Test: `upande_coffee/weighbridge/test_weighbridge_reports.py`

**Interfaces:**
- `bin_movements.execute(filters)` filters: `from_date`, `to_date` (default this week), `warehouse` (optional bin), `view` ∈ `Daily balance | Dry mill trips | Unweighed moves`.
  - Daily balance columns: date, bin, opening_kg, in_tables_kg, in_bin_kg, out_dry_mill_kg, out_bin_kg, closing_kg, awaiting_office (count of Valid `Tables → storage bins` tickets with `links.location` = bin and `allocation_status = "To Allocate"`). Opening/closing from Stock Ledger Entry `qty_after_transaction` summed over parchment items; ins/outs from SLE grouped by `voucher_type` → ticket via the allocation (`Coffee Intake.weighbridge_ticket`, DA `type_removals.weighbridge_ticket`, allocation `stock_entry`).
  - Dry mill trips: ticket, created_at, bin, net_kg, coffee_intake, intake_status (none/draft/posted), posted_kg, flag (`no intake`, `draft over 1 day`, `kg differs`).
  - Unweighed moves: SLEs out of a bin warehouse (`actual_qty < 0`) whose voucher has no weighbridge ticket link.
- `kg_per_debe_by_block.execute(filters)` filters `from_date`, `to_date`; columns: week (ISO), block, kg, debes, kg_per_debe, trips, single_block_trips, single_block_kg_per_debe; source = Harvest Pickup Detail of pickups with `weighbridge_ticket` set. Report summary: share of pickups in range with a tractor.

- [ ] **Step 1: Failing tests:** `test_daily_balance_adds_up` (one tables→bins via submitted DA allocation 500 kg, one bins→dry mill auto 200 kg → closing = opening + 500 − 200, `out_dry_mill_kg == 200`); `test_dry_mill_trip_without_intake_flagged`; `test_unweighed_move_listed` (manual Material Transfer out of BIN 1); `test_kg_per_debe_single_block_column`.
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement** with frappe.qb / `frappe.db.sql` (no aggregate `fields=` in `get_all` — v16 rejects them).
- [ ] **Step 4: Run** — PASS; then open both reports in the browser on `webstore.localhost` logged in as a Coffee Harvest Manager test user (create `wb.supervisor.test@example.com` / `admin` with that role if missing) and check every view renders.
- [ ] **Step 5: Commit** `feat(weighbridge): Bin Movements and Kg per Debe reports`.

---

### Task 8: PC app — cache extras, send links

**Files:**
- Modify: `wscales/sync.py` (store `extras` from `pull`; `pull_extras` every 120 s in the sync loop; `PULL_KEYS` unchanged)
- Modify: `wscales/store.py` (`links TEXT` column on `waiting` and `tickets` via the existing add-column migration loop; `"links"` in `SYNC_TICKET_FIELDS` and the save/complete column tuples; `_clean` normalises links to a JSON object string)
- Modify: `wscales/api.py` (`_record` validates `form["links"]` against the load type's `link_kind`)
- Test: `tests/test_sync.py`, `tests/test_store.py`, `tests/test_api.py`

**Interfaces:**
- Produces: `Store.cache_get("extras")` → `{"records", "locations", "bookings", "as_of"}` (missing keys = empty); `Syncer.pull_extras_now()`; the 120 s extras pull runs only when the cached config has `trip_links` = 1, and a failed extras pull is logged and never marks sync as failed.
- Produces: `_record` rules — when `trip_links` is off or the load type's kind is blank/unknown: `links = {}` whatever the form sent. Otherwise `pickup`: `links.records` = non-empty list of names all in cached records; `bin`: `links.location` in cached locations and active; `bin_pair`: `location` ≠ `to_location`, both cached; `booking`: `links.booking` in cached bookings for `party_name`. In every kind the operator may choose **Not in the list** → `links = {}` (ticket goes to the office). Errors raise `ApiError` using the load type's `link_label`: `"Choose the {label}"` (lower-cased label).
- Produces: `AppApi.location_view(load_type: str) -> list[{"name","label","kind","held_kg","capacity_kg","pending_kg","usable","reason"}]` — `pending_kg` = net of this PC's tickets saved since `extras.as_of` that touched the bin (+ in, − out by link kind); `usable=False` with reason when inactive or (for `bin` into-bin kinds) full.
- Produces: `AppApi.records_for(vehicle: str) -> {"match": [..], "others": [..]}` by `vehicle_key`; `AppApi.bookings_for(party: str) -> list`.

- [ ] **Step 1: Failing tests:** `test_pull_caches_extras`; `test_extras_pulled_every_120s_only_when_trip_links_on` (fake clock); `test_extras_failure_does_not_fail_sync`; `test_links_saved_and_synced`; `test_location_trip_requires_location`; `test_not_in_list_sends_empty_links`; `test_trip_links_off_drops_links`; `test_unknown_kind_drops_links`; `test_old_erp_pull_without_extras_weighs_as_before` (pull payload with no `extras`/`link_kind` → complete() works, ticket synced without `links`); `test_record_matched_by_vehicle_ignoring_spaces` (`"kTCB 485 h"` → match); `test_location_view_counts_unsynced_tickets`; `test_location_pair_same_refused`; `test_error_uses_link_label`.
- [ ] **Step 2: Run** `python -m pytest -q` — new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — all PASS.
- [ ] **Step 5: Commit** `feat: cache bins, pickups and bookings from the ERP and send links with tickets`.

---

### Task 9: PC app — operator screen

**Files:**
- Modify: `wscales/ui/app.js`, `wscales/ui/index.html`, `wscales/ui/app.css`
- Modify: `wscales/__init__.py` (VERSION `1.2.0`)
- Test: `tests/test_api.py` (API shapes the UI calls); manual run `python -m wscales --simulate --browser 8765`

**Interfaces:**
- Consumes: Task 8 `location_view`, `records_for`, `bookings_for`, `state()["extras_as_of"]` (add to `state`).
- UI behaviour (from the spec, exact copy):
  - Net row: big net, under it `loaded {first} − empty {second}` (order by direction).
  - All picker titles use the load type's `link_label`; every picker ends with **Not in the list**.
  - `pickup` kind: on vehicle entry, one match → banner `"{name} · {count} {count_label} · {lines joined ' · '}"` with **Confirm**; none/several → picker list (date, vehicle, lines, count); multi-select allowed. After the second weight, when the chosen records' counts sum > 0: `Net {net} kg · {count} {count_label} · {net/count:.1f} kg per {count_label without trailing s}`.
  - `bin` / `bin_pair` kinds: location cards with kind, held, capacity, fill bar; unusable cards greyed with reason. After the second weight: `{label} ({kind}): {before} → {after} kg`; over capacity = warning text, not a block.
  - `booking` kind: after choosing the party, list its bookings (label, date); auto-select when exactly one.
  - Header note when extras are older than 5 min: `Lists as of HH:MM`.
  - Nothing new shows when `trip_links` is off — the screen is identical to 1.1.1 apart from the net breakdown.
- [ ] **Step 1:** Add `test_state_reports_extras_age` and `test_net_breakdown_in_state` (if the breakdown is computed server-side) — FAIL.
- [ ] **Step 2:** Implement UI + version bump.
- [ ] **Step 3:** Run pytest — PASS. Run the app with `--simulate --browser 8765` against bench KWB and walk one trip of each kind; screenshot each after-weigh panel.
- [ ] **Step 4: Commit** `feat: trip pickers for pickups, bins and bookings; net breakdown (1.2.0)`.

---

### Task 10: Coffee phone app — tractor required

**Files:**
- Modify: `app/(tabs)/pickup/new.tsx`, `lib/coffee.ts` (pickup payload)
- Test: `__tests__/` new `pickup-tractor.test.tsx`

- [ ] **Step 1: Failing test:** saving a new pickup without a tractor shows `Choose the tractor` and sends nothing; with a tractor the payload has `tractor`.
- [ ] **Step 2: Run** `npx jest pickup-tractor` — FAIL.
- [ ] **Step 3: Implement** (tractor picker from Assets with item group/item code `Tractor`/`Tractors`, as the existing form loads them).
- [ ] **Step 4: Run** `npx jest` — all PASS.
- [ ] **Step 5: Commit** `feat(pickup): tractor is required`. Do not build or publish OTA without asking.

---

### Task 12: Proper ticket print with the Endebess Coffee logo by default

**Files:**
- Create: `upande_coffee/public/images/endebess_coffee_logo.png` (copy of live `/files/endebess_Coffee_Logo.png`, 1765×632 PNG, 111,852 bytes — already downloaded to `/tmp/claude-1000/logo/endebess_coffee_logo.png`)
- Modify: `upande_coffee/weighbridge/setup.py` (new `ensure_print_defaults()` in `after_migrate`)
- Modify: `upande_sensors/upande_sensors/print_format/weighbridge_ticket_a5/weighbridge_ticket_a5.json` (render from `print_layout(scale)`: logo, title, company name/details, fields per `fields` switches, signatures, footer — the same layout the PC prints)
- Modify: `wscales/ticket.py` only if the PC's HTML needs the same blocks (logo height/align already supported)
- Test: `upande_coffee/weighbridge/test_weighbridge_allocation.py`, `upande_sensors/.../test_weighbridge.py`

**Interfaces:**
- `ensure_print_defaults()`: only when Sensor Settings `print_logo` is blank — create a public File `endebess_coffee_logo.png` (attached to Sensor Settings) from the app image and set `print_logo` to its `file_url`; when `print_company_name` is blank set it to `"Endebess Coffee"`; never overwrite a set value. Other farms override per scale (Task 1 fields).
- ERP print format: Jinja calls `upande_sensors.api.weighing_config.print_layout` for the ticket's scale (expose via `jenv` method in sensors hooks if not already allowed); A5, `page-size` set in a `.print-format{}` rule (wkhtmltopdf ignores `@page`); logo with explicit `max-height` in mm and `width:auto` so browser and PDF match.

- [ ] **Step 1: Failing tests:** `test_print_defaults_seed_logo_once` (blank → File created + `print_logo` set + company name "Endebess Coffee"; set value kept on re-run); `test_ticket_print_format_shows_layout_logo` (render `frappe.get_print("Weighbridge Ticket", t, "Weighbridge Ticket A5")` → contains `data:image/png;base64`, the title and both signature labels).
- [ ] **Step 2: Run** — FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — PASS. Then check by eye: print view in the browser AND the PDF (server on :8003 for webstore.localhost PDFs), plus a PC-printed ticket from the simulator; logo the same size in all three.
- [ ] **Step 5: Commit** (coffee and sensors separately) `feat(weighbridge): Endebess Coffee logo as the default ticket logo; ERP ticket print uses the shared layout`.

---

### Task 11: End-to-end on the bench and go-live notes

**Files:**
- Create: `upande_coffee/dev/e2e_weighbridge_movements.py` (bench execute script; makes its own copies, cleans up)
- Modify: `upande_coffee/docs/weighbridge.md` (go-live section)

- [ ] **Step 1:** Script, run as the real users (device user pushes, `wb-receiver@upande.local` office, a Coffee Harvest Manager supervisor): one trip of each kind through `wb.push` with links → assert allocations, posted stock, report rows. Run: `bench --site webstore.localhost execute upande_coffee.dev.e2e_weighbridge_movements.run` → prints `OK` per kind.
- [ ] **Step 2:** Go-live notes in `docs/weighbridge.md`: deploy sensors + coffee, migrate; switch **Trip links** on for scale ECE only; set Coffee Settings Estate Customer + Estate Order Item; check link kinds on live load types (live has only the Cherry type — add the coffee crop types); disable the live DA Server Script "Drying Assignment - fix Completed capacity recheck"; give Coffee Receiver Harvest Pickup submit (existing trap); upload PC 1.2.0 in PC App Updates (version typed = exe VERSION); one-week parallel run then compare Bin Movements with a physical count.
- [ ] **Step 3: Commit** `docs(weighbridge): e2e script and go-live steps for movements and auto-allocation`.
