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

## Review Focus

1. **Ticket arrives twice** (outbox retry after a timeout): `_same_ticket_or_clash` returns `exists`; auto-allocate must not run a second time or create a second allocation → test in Task 6.
2. **Auto-allocation fails half-way** (e.g. intake submit throws on a bin with no stock): nothing posted, ticket stays `To Allocate` with `allocation_flag` starting `To check:` → test in Task 6.
3. **Pickup offered on the PC but weighed by another ticket meanwhile** (two trucks, offline PC): second auto-allocation fails cleanly to "To check" → test in Task 6.
4. **First trip of a new week and two tickets in the same push**: only one estate SO for the week → test in Task 4.
5. **Cancelling an auto-allocated intake trip**: cancels the submitted Coffee Intake (reverses stock) and leaves the ticket `To Allocate` → test in Task 5.

---

### Task 1: Sensors — `link_kind`, ticket `links`, extras hook, auto-allocate hook

**Files:**
- Modify: `upande_sensors/upande_sensors/doctype/weighing_load_type/weighing_load_type.json` (new Select `link_kind`, options `\npickup\nbin\nbin_pair\nbooking`, after `allocation_handler`)
- Modify: Weighbridge Ticket doctype json (new JSON field `links`, read-only, after `extra`)
- Modify: `upande_sensors/upande_sensors/api/weighbridge.py` (`pull`, `_apply_ticket`, new `pull_extras`, new `_after_ticket_insert`)
- Modify: `upande_sensors/upande_sensors/hooks.py` (declare empty `weighbridge_pull_extras = []`, `weighbridge_auto_allocate = []`)
- Test: `upande_sensors/upande_sensors/api/test_weighbridge.py`

**Interfaces:**
- Produces: hook `weighbridge_pull_extras` = list of dotted paths, each `fn(bridge: frappe._dict) -> dict`; results merged into `pull()["extras"]` (later keys win).
- Produces: `@frappe.whitelist() pull_extras(weighbridge: str) -> {"extras": dict, "server_time": str}` (device-user check via `_device_bridge`).
- Produces: hook `weighbridge_auto_allocate` = list of dotted paths, each `fn(ticket_name: str) -> None`; called after a NEW ticket insert when `allocation_status == "To Allocate"` and `links` is non-empty, via `frappe.enqueue(path, ticket_name=..., enqueue_after_commit=True, now=frappe.flags.in_test)`. Not called on `exists`.
- Produces: `pull()["load_types"][i]["link_kind"]` (str, `""` when unset); ticket field `links` (dict or None).

- [ ] **Step 1: Write failing tests** in `test_weighbridge.py`:
  - `test_pull_carries_link_kind_and_extras`: set a load type's `link_kind="bin"`; patch `frappe.get_hooks` for `weighbridge_pull_extras` to a test function returning `{"bins": [1]}`; assert `pull(...)["load_types"][..]["link_kind"] == "bin"` and `pull(...)["extras"] == {"bins": [1]}`.
  - `test_ticket_links_stored_and_capped`: push a ticket with `links={"bin": "BIN 1 - KL"}` → stored dict equal; push one whose `json.dumps(links)` > 2000 chars → result status `error`, message contains `links`.
  - `test_auto_allocate_hook_called_once`: hook records calls; push the same ticket twice → recorded `[ticket_no]` exactly once; a ticket without `links` → not called.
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
- Produces: `link_kind` is set on existing seeded rows only when blank (a site's own choice is kept).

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
- Produces: `pull_extras(bridge) -> {"open_pickups": list, "bins": list, "bookings": list, "as_of": str}` where
  - open pickup = `{"name", "date", "tractor", "tractor_plate" (Asset.asset_name, stripped, upper), "plate_key" (plate without spaces), "total_buckets", "blocks": [{"block", "buckets"}], "owner"}` — pickups with `docstatus 0`, state in `OPEN_PICKUP_STATES`, no `weighbridge_ticket`, `date >= today − 1`;
  - bin = `{"warehouse", "parchment_type", "capacity_kg", "held_kg", "active"}` from `bin_rows(active_only=False)`;
  - booking = `{"sales_order", "customer", "outturn", "date"}` — submitted Sales Orders whose customer is not internal, `custom_outturn_number` set, `transaction_date >= today − 30`, and no Coffee Intake with `docstatus < 2` on them.

- [ ] **Step 1: Failing tests:** `test_open_pickup_listed_with_plate_key` (pickup with tractor Asset named `" KTCB 485H"` → `plate_key == "KTCB485H"`, blocks listed); `test_weighed_pickup_not_listed`; `test_bins_report_held_kg`; `test_booking_listed_until_intake_exists`.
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
  - Cherry: `{"harvest_pickups": [str, ...]}` → rows from `_split_rows`.
  - Internal intake: `{"bin": str}` → one row `{parchment_type: bin's type item, qty_kg: net, bags: ticket.bags, warehouse: bin}`, `sales_order = week_order(ticket.posting_date)`.
  - Outgrower: `{"sales_order": str}` → one row `{parchment_type: ticket.item or Coffee Settings parchment_item, qty_kg: net, bags: ticket.bags}`.
  - Bin → bin: `{"bin": from, "to_bin": to}`.
  - Drying removal: returns without doing anything (office step); the bin from `links["bin"]` is used only by the office form pre-fill (Step 3 below).
- Behaviour: runs under `frappe.set_user("Administrator")` (restore the previous user in `finally`); inside a savepoint; on any exception rolls back to the savepoint and sets the ticket `allocation_flag = "To check: " + message[:120]` via `frappe.db.set_value` (status stays `To Allocate`) and adds an `_erp_event`-style "AUTO_FAILED" event; skips when the ticket is not `Valid` / `To Allocate` or an allocation already exists.
- Produces: office pre-fill — `coffee_weighbridge_allocation.js` `ticket` change: when the ticket has `links.bin` and handler `Coffee Drying Removal`, add one row with `warehouse = links.bin`, `qty_kg = net_kg`.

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
  - Daily balance columns: date, bin, opening_kg, in_tables_kg, in_bin_kg, out_dry_mill_kg, out_bin_kg, closing_kg, awaiting_office (count of Valid `Tables → storage bins` tickets with `links.bin` = bin and `allocation_status = "To Allocate"`). Opening/closing from Stock Ledger Entry `qty_after_transaction` summed over parchment items; ins/outs from SLE grouped by `voucher_type` → ticket via the allocation (`Coffee Intake.weighbridge_ticket`, DA `type_removals.weighbridge_ticket`, allocation `stock_entry`).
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
- Produces: `Store.cache_get("extras")` → `{"open_pickups", "bins", "bookings", "as_of"}`; `Syncer.pull_extras_now()`.
- Produces: `_record` rules — `pickup`: either `links.harvest_pickups` = non-empty list of names all present in the cached open pickups, or `links = {}` when the operator taps **Not in the list** (the ticket then goes to the office as today; the auto hook skips empty links); `bin`: `links.bin` in cached bins and active; `bin_pair`: `bin` ≠ `to_bin`, both cached; `booking`: `links.sales_order` in cached bookings for `party_name`; blank kind: `links = {}`. Errors raise `ApiError` with operator wording, e.g. `"Choose the bin"`, `"Choose the pickup on this tractor"`.
- Produces: `AppApi.bin_view(load_type: str) -> list[{"warehouse","parchment_type","held_kg","capacity_kg","pending_kg","usable","reason"}]` — `pending_kg` = net of this PC's tickets saved since `extras.as_of` that touched the bin (+ in, − out by link kind); `usable=False` with reason when inactive or (for `bin` into-bin kinds) full.
- Produces: `AppApi.pickups_for(vehicle: str) -> {"match": [..], "others": [..]}` by `plate_key`; `AppApi.bookings_for(party: str) -> list`.

- [ ] **Step 1: Failing tests:** `test_pull_caches_extras`; `test_extras_pulled_every_120s` (fake clock); `test_links_saved_and_synced`; `test_bin_trip_requires_bin`; `test_pickup_matched_by_plate_ignoring_spaces` (`"kTCB 485 h"` → match); `test_bin_view_counts_unsynced_tickets`; `test_bin_pair_same_bin_refused`.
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
- Consumes: Task 8 `bin_view`, `pickups_for`, `bookings_for`, `state()["extras_as_of"]` (add to `state`).
- UI behaviour (from the spec, exact copy):
  - Net row: big net, under it `loaded {first} − empty {second}` (order by direction).
  - Pickup kind: on vehicle entry, one match → banner `"{name} · {debes} debes · Blocks {blocks}"` with **Confirm**; none/several → picker list (date, tractor, blocks, debes); multi-select allowed. After the second weight: `Net {net} kg · {debes} debes · {net/debes:.1f} kg/debe`.
  - Bin kinds: bin cards with type, held, capacity, fill bar; unusable cards greyed with reason. After the second weight: `{bin} ({type}): {before} → {after} kg`; over capacity = warning text, not a block.
  - Booking kind: after choosing the party, list its bookings (outturn, date); auto-select when exactly one.
  - Header note when extras are older than 5 min: `Bins/pickups as of HH:MM`.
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

### Task 11: End-to-end on the bench and go-live notes

**Files:**
- Create: `upande_coffee/dev/e2e_weighbridge_movements.py` (bench execute script; makes its own copies, cleans up)
- Modify: `upande_coffee/docs/weighbridge.md` (go-live section)

- [ ] **Step 1:** Script, run as the real users (device user pushes, `wb-receiver@upande.local` office, a Coffee Harvest Manager supervisor): one trip of each kind through `wb.push` with links → assert allocations, posted stock, report rows. Run: `bench --site webstore.localhost execute upande_coffee.dev.e2e_weighbridge_movements.run` → prints `OK` per kind.
- [ ] **Step 2:** Go-live notes in `docs/weighbridge.md`: deploy sensors + coffee, migrate; set Coffee Settings Estate Customer + Estate Order Item; check link kinds on live load types (live has only the Cherry type — add the coffee crop types); disable the live DA Server Script "Drying Assignment - fix Completed capacity recheck"; give Coffee Receiver Harvest Pickup submit (existing trap); upload PC 1.2.0 in PC App Updates (version typed = exe VERSION); one-week parallel run then compare Bin Movements with a physical count.
- [ ] **Step 3: Commit** `docs(weighbridge): e2e script and go-live steps for movements and auto-allocation`.
