# Post Harvest in upande_coffee Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** add the missing post-harvest steps to the live coffee module's own documents. These are routes, anaerobic containers, moisture, bins by grade, weighbridge trips with bags and gain/loss, and the harvest-week season-long outturn number. Then add the Post Harvest screens and point the phone at them.

**Architecture:** the existing documents stay: Drying Assignment, Coffee Intake, Sales Order and Outturn Statement. New rules sit in small modules under `upande_coffee/post_harvest/`: `routes.py`, `bins.py`, `moisture.py`, `trips.py` and `outturn.py`. The existing controllers call into them. The read API is `upande_coffee/api/post_harvest.py`. The page is `www/post-harvest.html`.

**Tech Stack:** Frappe v16 / ERPNext 16 on the bench site webstore.localhost (:8012). The phone is the Expo app in ~/vscodeProjects/upande-coffee-mobile.

**Spec:** `docs/superpowers/specs/2026-12-08-post-harvest-in-upande-coffee-design.md`

## Global Constraints

- Work on branch `post-harvest` of apps/upande_coffee. Commit as ghost-mann <iamaob8@protonmail.com>, with no Claude or Co-Authored-By lines.
- The PR is a **draft** to teddy5456/Upande_coffee, base `upande_coffee`. Nothing is deployed and nothing is written to live. Live checks are REST GET only.
- New fields only. Old documents must stay valid: a row with an empty `route` is not checked against the route rule, and if the Bins table is empty there is no bin check.
- Routes: Wet Mill → P1, P2, P3, PL, Mbuni. Aerobic → Naturals. Anaerobic → Anaerobic (a new Parchment Type with the item `Coffee Parchment-Anaerobic`).
- `bag_tare_kg` defaults to 0.6. `bag_weight_kg` (60 kg clean bag) is untouched.
- Outturn number `{WW}EM{NNNN}`: WW = `_harvest_week(custom_harvest_date)`. NNNN = this season's max + 1. The setting `outturn_lot_resets` takes "Every season" (default) or "Every week".
- Moisture is a warning only. Target `target_moisture_pct` defaults to 12.
- Escape `_` in SQL LIKE, except deliberate one-character wildcards, which get a comment.
- After every migrate, revert the bench side effects:
  - `git -C apps/upande_travel checkout -- upande_travel/desktop_icon/upande_travel.json`
  - `git -C apps/upande_webstore checkout -- upande_webstore/desktop_icon/upande_webstore.json`
- Restart :8012 only with `/tmp/claude-1000/s/391671875222/scratchpad/restart8012.sh`.
- Tests live in `upande_coffee/dev/e2e_post_harvest.py`, run with `bench --site webstore.localhost execute upande_coffee.dev.e2e_post_harvest.run`. It has one function per task (`t1_routes()` …). `run()` calls them in order and rolls everything back. It reuses `bal`, `check` and `expect_error` from `dev/e2e_stock_flow.py`.
- `dev/e2e_stock_flow.run` and `tests/test_harvest_week.py` must keep passing.

## Review Focus

1. A live Drying Assignment saved before this change (no route, coffee type Honey/P4) is re-saved. It must save unchanged. Test it in Task 1.
2. An anaerobic container's cherry was already taken by that day's wet-mill assignment. Filling the container must be refused with the kg actually left. Test it in Task 4.
3. A trip's bags weigh more than the gross. It must be refused, not booked as negative net. Test it in Task 5.
4. A Sales Order is re-saved after its number is stamped. The number must never change, even if the harvest date is edited. Test it in Task 6.
5. A bin's type is changed in Coffee Settings while the bin holds another type. This must be refused, naming the kg held. Test it in Task 2.

---

### Task 0: Free the bench from the separate app

**Files:** none in the repo. Bench only.

- [ ] Back up the bench rows: `mysqldump -uroot -proot _78bd6af85ecebe5d "tabDrying Table Removal" > scratchpad/dtr_backup.sql`.
- [ ] Run `bench --site webstore.localhost uninstall-app upande_coffee_postharvest --yes --no-backup`. Then remove it from sites/apps.txt and the env (`pip uninstall`). Keep the repo folder as reference.
- [ ] Run `bench --site webstore.localhost reload-doc upande_coffee doctype drying_table_removal`, then migrate. Re-insert the backed-up rows where `parenttype='Drying Assignment'`, using only the columns Teddy's child has.
- [ ] Verify: `tabDocType` has `Drying Table Removal`, module `Upande Coffee`, istable 1. `bench --site webstore.localhost execute upande_coffee.dev.e2e_stock_flow.run` ends without AssertionError. Record the baseline output.

### Task 1: Routes, the Anaerobic type, new settings

**Files:**
- Modify `upande_coffee/upande_coffee/doctype/drying_table_entry/drying_table_entry.json`:
  - add `route` (Select `\nWet Mill\nAerobic\nAnaerobic`, default `Wet Mill`, in_list_view)
  - add `anaerobic_container` (Link Anaerobic Container, depends_on route=='Anaerobic'). Task 4 creates the doctype; add the field there if ordering demands.
  - add `Naturals\nAnaerobic` to `coffee_type`'s options
- Modify `coffee_settings.json` with a "Post Harvest" section:
  - `bag_tare_kg` Float, default 0.6
  - `target_moisture_pct` Float, default 12
  - `outturn_lot_resets` Select `Every season\nEvery week`, default Every season
  - `post_harvest_bins` Table, Coffee Bin Setting (Task 2)
- Modify `upande_coffee/fixtures/parchment_type.json` and the `hooks.py` fixture filter: add `Anaerobic`.
- Modify `parchment.setup_parchment_types`: create the Item `Coffee Parchment-Anaerobic` if it is missing. Copy item_group, stock_uom, has_batch_no and valuation fields from `Coffee Parchment-Naturals`. Add a `SHEET_DEFAULTS["Anaerobic"]` equal to the Naturals factors.
- Create `upande_coffee/post_harvest/__init__.py` and `routes.py`.
- Modify `drying_assignment.py` `_validate_tables`: call `routes.check_rows(self)`.
- Create the test file `upande_coffee/dev/e2e_post_harvest.py` with `t1_routes()`.

**Interfaces:** Produces:
- `routes.ROUTE_TYPES: dict[str, set[str]]`
- `routes.check_rows(da) -> None`, which raises `frappe.ValidationError`
- `routes.is_anaerobic(da) -> bool`

- [ ] Write `t1_routes()`. It asserts these, using expect_error with the quoted substring:
  - a DA row with route Aerobic and type P1 is refused (`"Aerobic coffee is Naturals"`)
  - Wet Mill + P1 saves
  - Aerobic + Naturals saves
  - a row with an empty route and type Honey saves (no route check)
  - a DA mixing an Anaerobic row with a Wet Mill row is refused (`"its own Drying Assignment"`)
  - `frappe.db.get_value("Parchment Type","Anaerobic","item") == "Coffee Parchment-Anaerobic"`
- [ ] Run it. It fails (the field doesn't exist).
- [ ] Implement:
  - the JSON fields and the fixture
  - `ROUTE_TYPES = {"Wet Mill": {"P1","P2","P3","PL","Mbuni"}, "Aerobic": {"Naturals"}, "Anaerobic": {"Anaerobic"}}`
  - `check_rows`: for each row with `route` and debes > 0, `parchment.parchment_type_for(coffee_type)` must be in `ROUTE_TYPES[route]`. The message is `"Row {idx}: {route} coffee is {types}, not {coffee_type}."`. If any row is Anaerobic, all rows with debes must be Anaerobic and name the same container; otherwise refuse with "… goes on its own Drying Assignment".
  - the setup item creation
- [ ] Migrate, revert the bench side effects, run `t1_routes` and `e2e_stock_flow`. Both pass.
- [ ] Commit: "Post Harvest: route per table row, Anaerobic parchment type, settings".

### Task 2: Bins by grade

**Files:**
- Create the child doctype `upande_coffee/upande_coffee/doctype/coffee_bin_setting/`: `warehouse` Link Warehouse reqd, `parchment_type` Link Parchment Type reqd, `capacity_kg` Float, `active` Check default 1.
- Create `upande_coffee/post_harvest/bins.py`.
- Modify `coffee_settings.py` `validate`: call `bins.check_settings(self)`.
- Modify `drying_assignment.py` `_validate_completion`: after `removal_by_item_bin()`, call `bins.check_targets(self.removal_by_item_bin())`.
- Modify `parchment.setup_parchment_types` (or a new `bins.seed()` in after_migrate): if the table is empty, add every `bin_warehouses()` warehouse with `parchment_type` = the type it holds most of now (from Bin qty by type item). Leave it blank and inactive when it holds only legacy COFFEE-PARCHMENT. Capacity 0 means no limit.

**Interfaces:** Produces:
- `bins.bin_rows(active_only=True) -> list[dict(warehouse, parchment_type, capacity_kg, active)]`
- `bins.held_kg(warehouse) -> dict[item, kg]`
- `bins.check_targets(item_bin_kg: dict[(item, warehouse), kg]) -> None`
- `bins.suggest(parchment_type, kg=0) -> list[dict(warehouse, room_kg, held_kg, fits)]`, sorted by most room
- `bins.check_settings(settings) -> None`

- [ ] Write `t2_bins()`. It asserts:
  - with BIN 1 set to P1 (capacity 1000), sending Naturals into BIN 1 on DA submit is refused (`"BIN 1 - KL holds P1"`)
  - sending 1,200 kg P1 is refused (`"room for"`)
  - an inactive bin is refused
  - `suggest("P1")[0]["warehouse"]` is the P1 bin with the most room
  - changing BIN 1 to P2 in settings while it holds P1 stock is refused (`"holds"`, with the kg)
  - with the Bins table empty, any bin is accepted
- [ ] Run it. It fails.
- [ ] Implement `bins.py` and the doctype. Use Bin `actual_qty` per type item for `held_kg`. A warehouse not in the table is refused once the table has rows (`"not a Post Harvest bin"`).
- [ ] Migrate, revert the side effects, run t1–t2 and `e2e_stock_flow`. Set the bins in the e2e setup so the old flow still passes.
- [ ] Commit: "Post Harvest: bins hold one parchment type, capacity checked, suggestions".

### Task 3: Moisture readings and the scale on removals

**Files:**
- Create the doctype `upande_coffee/upande_coffee/doctype/moisture_reading/`. It is not submittable and is named `MR-.YYYY.-.#####`. Fields:
  - `drying_table` Link reqd
  - `drying_assignment` Link
  - `reading_time` Datetime, default now
  - `moisture_pct` Float reqd (0–60)
  - `remarks` Small Text

  Permissions: Coffee Harvest Manager full; Coffee Harvest User, Coffee Clerk and Coffee Receiver create/read.
- Modify `drying_table.json`: add read-only `latest_moisture_pct` Float and `latest_moisture_at` Datetime.
- Create `upande_coffee/post_harvest/moisture.py`.
- Modify the removal rows: `drying_table_removal.json`, `drying_type_removal.json` and `full_batch_bin_entry.json`. Add `moisture_pct` Float and `scale` Data.
- Modify `drying_assignment.py` `before_submit`: call `moisture.warn_before_off(self)`.

**Interfaces:** Produces:
- `moisture.set_latest(drying_table) -> None`, called from the Moisture Reading's after_insert, on_update and on_trash
- `moisture.warn_before_off(da) -> list[str]`, which returns the warnings and msgprints them
- `moisture.history(drying_table, limit=30) -> list[dict]`

- [ ] Write `t3_moisture()`. It asserts:
  - after readings of 30 then 11.5, the table's latest is 11.5
  - deleting the 11.5 reading restores 30
  - submitting a DA whose table's latest is 30 succeeds, and `warn_before_off` returns one warning containing `"30"`
  - a table with no reading gives a "no reading" warning
- [ ] Run it. It fails.
- [ ] Implement. `set_latest` uses the newest reading by `reading_time`.
- [ ] Migrate, run t1–t3, and commit: "Post Harvest: moisture readings per table, scale and moisture on removals".

### Task 4: Anaerobic containers

**Files:**
- Create the doctype `upande_coffee/upande_coffee/doctype/anaerobic_container/`, autoname field:`container_name`. Fields:
  - `container_name` Data reqd
  - `warehouse` Link Warehouse reqd
  - `capacity_kg` Float
  - `active` Check
  - read-only `current_batch` Link Batch and `cherry_kg` Float
- Create `upande_coffee/post_harvest/anaerobic.py`. The form JS gets a "Fill from wet mill" button (batch, kg, date) that calls `anaerobic.fill`.
- Modify `drying_assignment.py`: `_make_load_entry(doc, want)` takes cherry from `routes.source_warehouse(doc)`, which is the container's warehouse when `routes.is_anaerobic(doc)`, otherwise the wet mill. After the load, `anaerobic.refresh(container)`.
- Modify `post_harvest/routes.py`: add `source_warehouse(da) -> str`.
- Setup (after_migrate, blanks only): create the warehouse `Coffee Anaerobic Containers - <abbr>` as a group under the wet mill's parent. Copy the wet mill's `custom_*` fields, the way `_ensure_tables_warehouse` does.

**Interfaces:** Produces:
- `anaerobic.fill(container: str, batch: str, kg: float, posting_date: str) -> str`: whitelisted, Coffee Harvest Manager / Coffee Clerk. It returns the Stock Entry name, a Material Transfer of the cherry batch from the wet mill to the container warehouse.
- `anaerobic.refresh(container) -> None`
- `routes.source_warehouse(da) -> str`

- [ ] Write `t4_anaerobic()`. It asserts:
  - filling 300 kg of a day's batch moves 300 kg of that batch from the wet mill into the container
  - filling more than the wet mill holds is refused (`"only"`, with the kg left)
  - an Anaerobic DA on the same batch loads from the container: container batch qty → 0, and the tables get Anaerobic wet parchment
  - submitting it with 120 kg dry into an Anaerobic bin puts `Coffee Parchment-Anaerobic` in that bin
  - a wet-mill DA for the same batch takes only the wet mill's remaining cherry
- [ ] Run it. It fails.
- [ ] Implement.
- [ ] Migrate, run t1–t4 and `e2e_stock_flow`, and commit: "Post Harvest: anaerobic containers; anaerobic assignments load from their container".

### Task 5: Weighbridge trips on Coffee Intake, totals on the order, outturn %

**Files:**
- Modify `coffee_intake_item.json`. Add:
  - `bags` Int
  - `gross_kg` Float
  - `tare_kg` Float, read-only
  - `net_kg` Float, read-only
  - `empty_bin` Check, label "Bin now empty"
  - `book_kg` Float, read-only
  - `gain_loss_kg` Float, read-only
- Modify `coffee_intake.json`: add `gain_loss_stock_entry` Link Stock Entry, read-only.
- Create `upande_coffee/post_harvest/trips.py`.
- Modify `coffee_intake.py`:
  - `validate` calls `trips.compute_rows(self)`
  - `_post_stock_entry` uses `row.book_kg` where it is set (else `qty_kg`) for the move out of the bin
  - `on_submit` calls `trips.post_gain_loss(self)` and `trips.refresh_order(self.sales_order)`
  - `on_cancel` cancels `gain_loss_stock_entry` first and refreshes the order
- Modify `coffee_weighbridge_allocation_row.json`: add `bags` Int.
- Modify `weighbridge/handlers.py` `_Intake.on_submit`: each intake row gets `gross_kg = qty_kg`, `bags = r.bags`, `qty_kg` left for compute_rows.
- Modify `custom_fields.py` (Sales Order, Coffee tab, read-only, no_copy): `custom_trips` Int, `custom_net_received_kg` Float, `custom_gain_loss_kg` Float.
- Modify `outturn_statement.json/.py`: add `outturn_pct` Percent, read-only = output_weight ÷ `_received_kg(doc)` × 100, set in validate.

**Interfaces:**
- Consumes: `bins.held_kg`
- Produces:
  - `trips.compute_rows(intake) -> None`. Per row with `gross_kg`:
    - tare = bags × `bag_tare_kg`
    - net = gross − tare. If net ≤ 0, refuse with "the bags weigh more than the coffee".
    - `qty_kg` = net
  - For internal rows it also sets:
    - held = the bin's qty of the row's item
    - book = held if `empty_bin` else min(net, held)
    - gain_loss = net − book when `empty_bin` or net > held, else 0
    - `qty_kg` = book
    - a msgprint warning when net > held and not `empty_bin`
  - `trips.post_gain_loss(intake) -> str | None`: a gain is a Material Receipt into the dry mill, a loss a Material Issue from the dry mill. Use `apply_coffee_defaults`, zero valuation, and the row's item. A batched item uses `intake._ensure_intake_batch`; an issue uses the intake's batch allocation helper.
  - `trips.refresh_order(sales_order) -> None`: sums the submitted intakes.

- [ ] Write `t5_trips()`, with the bin holding 270 kg P1 and `bag_tare_kg` 0.6. It asserts:
  - trip 1: gross 202.4, bags 4 → net 200, book 200, bin 70 left, dry mill +200
  - trip 2: gross 73.2, bags 2, empty_bin → net 72, book 70, gain 2, bin 0, dry mill +72
  - a 5-bag 2.0 kg gross trip is refused (`"bags weigh more"`)
  - an outgrower trip of gross 606, 10 bags puts net 600 into the dry mill
  - the SO shows trips 2, net received 272 and gain/loss 2
  - cancelling trip 2 restores the bin to 70 and the SO to trips 1
  - a weighbridge allocation (Coffee Internal Intake) with a row of 101.2 kg and 2 bags creates an intake row with gross 101.2, bags 2, net 100
  - the Outturn Statement `outturn_pct` = output ÷ net received × 100 (±0.01)
- [ ] Run it. It fails.
- [ ] Implement.
- [ ] Migrate, run t1–t5 and `e2e_stock_flow` (old intakes without gross must post exactly as before), plus `bench --site webstore.localhost run-tests --module upande_coffee.weighbridge.test_weighbridge_allocation`.
- [ ] Commit: "Post Harvest: weighbridge trips with bags, tare and gain/loss; order totals; outturn %".

### Task 6: Outturn number from the harvest week, counting through the season

**Files:**
- Modify `custom_fields.py`: add the Sales Order field `custom_harvest_date` Date. It goes after `custom_outturn_number`, is visible on Endebess orders and has allow_on_submit 0. The description is "Day the coffee was picked; gives the outturn number its week."
- Create `upande_coffee/post_harvest/outturn.py`.
- Modify `selling_hooks.py`:
  - extract `_season_origin(on_date) -> date` from `_harvest_week`. `_harvest_week` keeps its behaviour, and `tests/test_harvest_week.py` passes.
  - `_assign_outturn_number(doc)` calls `outturn.fill_harvest_date(doc)`, then uses `outturn.next_number(doc.custom_harvest_date, doc.transaction_date)`. It still returns early when a number exists.
- Modify `public/js/sales_order.js`: on Endebess orders, when `custom_harvest_date` is empty and the customer is internal, fill it from `outturn.preview`. Set the intro to "Harvest week {w}: the outturn number will be about {n}."

**Interfaces:** Produces:
- `outturn.oldest_unbooked_day() -> date | None`: the earliest `Batch.manufacturing_date` (or the date parsed from `CHERRY-<date>`) of batches on submitted Drying Assignments, later than the latest `custom_harvest_date` on submitted internal Endebess SOs. If there is none later, the newest such batch day. The SO has no grade lines, so there is no type filter. This is a deviation from the spec, noted.
- `outturn.fill_harvest_date(so) -> None`:
  - internal customer: fills when blank
  - external: throws "Enter the harvest date…" when blank
  - always throws "cannot be after the order date" when harvest > transaction_date
- `outturn.next_number(harvest_date, order_date) -> str`:
  - WW = `_harvest_week(harvest_date)`
  - the pattern `__EM____` for Every season (deliberate wildcards, with a comment), else `{WW}EM____`
  - over `tabSales Order.custom_outturn_number` with `transaction_date >= _season_origin(order_date)`, FOR UPDATE
  - NNNN = max of the last 4 digits + 1
- `outturn.preview(harvest_date=None, transaction_date=None, customer=None) -> dict(harvest_date, week, number)`, whitelisted

- [ ] Write `t6_outturn()`. It asserts:
  - an internal SO with no harvest date gets the oldest unbooked day, and its number starts with that day's week
  - an outgrower SO with no harvest date is refused
  - harvest after the order date is refused
  - two SOs harvested in weeks 8 and 10, ordered the same day, get consecutive NNNN: `08EM000k`, then `10EM000k+1`
  - with `outturn_lot_resets` = Every week, a new week starts at 0001
  - re-saving an SO with an edited harvest date keeps its number
- [ ] Run it. It fails.
- [ ] Implement.
- [ ] Migrate, run t1–t6, `e2e_stock_flow` and `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_harvest_week`.
- [ ] Commit: "Outturn number: week of the harvest date, lot counts through the season".

### Task 7: Post Harvest read API

**Files:**
- Create `upande_coffee/api/post_harvest.py`.
- Test: `t7_api()`.

**Interfaces:**
- Consumes: Tasks 1–6.
- Produces, all whitelisted, guarded by the roles Coffee Harvest Manager, Coffee Harvest User, Coffee Clerk, Coffee Receiver and System Manager:
  - `options()`: grades with types and items, routes, tables, containers, `bins.bin_rows()`, `bag_tare_kg`, `target_moisture_pct`, `outturn.preview()`
  - `overview(days=14)`: kg at each stage by type (wet mill cherry, containers, tables wet, bins by type, dry mill by type, clean by grade), open DAs, tables in use or without a reading today, open outturns, last outturn
  - `harvest_days(days=30)`: per cherry batch day, the pickups' kg and blocks, routed kg per route, DAs, and status (Received / On tables / Off the tables)
  - `tables()`: each table with its debes by type and route, harvest day, and latest moisture
  - `moisture_history(table, limit=30)`
  - `bins()`: `bin_rows` plus held kg and room
  - `suggest_bins(parchment_type, kg=0)`
  - `bookings(status=None, limit=50)`: Endebess SOs with outturn, harvest date, week, trips, net, gain/loss, milled kg, outturn %
  - `booking(name)`: the SO, its intakes with rows, and its outturn statement grades
  - `stock_trace(from_date, to_date)`: kg through each step in the period
  - `workspace_summary()`: the navigation block figures

- [ ] Write `t7_api()`. With t1–t6's documents still in place (call it before the rollback), it asserts each method returns its keys and that the figures equal the e2e's known values. For example, `bins()` has the P1 bin with held 0 after the trips, and `bookings()` has the SO with `outturn_pct`. Call it as a user with only Coffee Clerk and as Guest. Guest gets `frappe.PermissionError`.
- [ ] Run it. It fails.
- [ ] Implement. Port the figures from `apps/upande_coffee_postharvest/upande_coffee_postharvest/api.py`, re-pointed to these doctypes.
- [ ] Run t1–t7 and commit: "Post Harvest read API".

### Task 8: Post Harvest page, workspace, sidebar, desk tile

**Files:**
- Create `upande_coffee/www/post-harvest.html` and `post_harvest.py`, ported from the separate app's page.
  - Views: Overview, Harvest days, Drying tables, Bins, Dry mill & outturns, Kilos through.
  - The Record links open the desk forms: Drying Assignment new, Moisture Reading new, Anaerobic Container, Coffee Settings#bins, Sales Order new (Endebess), Coffee Intake new, Outturn Statement new.
  - Login is required. Use `/desk/...` links on v16.
- Create the workspace `upande_coffee/upande_coffee/workspace/post_harvest/post_harvest.json` and the sidebar `upande_coffee/workspace_sidebar/post_harvest.json`.
  - Sidebar groups: Cherry in (Harvest Pickup, Anaerobic Container), Drying (Drying Assignment, Moisture Reading, Drying Table), Bins (Coffee Settings), Dry mill (Sales Order, Coffee Intake, Outturn Statement, Coffee Weighbridge Allocation), Settings.
- Add the fixture Custom HTML Block "Post Harvest Navigation" and its hooks filter. It calls `upande_coffee.api.post_harvest.workspace_summary`.
- Modify `upande_coffee/desk.py`: add a "Post Harvest" desktop icon linking `/desk/post-harvest`, using the same pattern as the Coffee icon. Add it to the saved layouts.

- [ ] Migrate, restart :8012 and log in as a Coffee Clerk test user. Use Playwright to screenshot `/post-harvest#overview`, `#tables`, `#bins` and `#mill`, and `/desk/post-harvest`.
- [ ] Verify: no page errors, the figures equal `api.post_harvest.overview()`, and the sidebar links open.
- [ ] Commit: "Post Harvest workspace, sidebar, navigation block and /post-harvest page".

### Task 9: The phone's Post Harvest tab

**Files** (repo ~/vscodeProjects/upande-coffee-mobile):
- `lib/factory.ts`: `API = 'upande_coffee.api.post_harvest'`. The writes become:
  - Drying Assignment (load tables, with route rows; removal rows on submit)
  - Moisture Reading
  - `anaerobic.fill`
  - Sales Order (booking, internal/outgrower, harvest date)
  - Coffee Intake (trip rows with bags, gross, empty_bin)
  - Outturn Statement
- the screens in `app/(tabs)/factory/*` and `components/factory/*`, which keep their layout
- `__tests__/factory*.test.ts(x)`

- [ ] Update the jest tests first:
  - the new method names
  - the doc shapes: `loadDoc`, which becomes a Drying Assignment with `table_assignments` `{drying_table, coffee_type, route, debes_quantity}`
  - `bookingDoc`, which becomes a Sales Order with `custom_harvest_date`
  - `receiptDoc`, which becomes a Coffee Intake with items `{parchment_type, source_warehouse, bags, gross_kg, empty_bin}`
- [ ] Run `npx jest`. It fails.
- [ ] Implement the changes.
- [ ] Run `npx jest`, `npx tsc --noEmit` and `npx expo lint`. All pass.
- [ ] Run `npm run test:live` against the bench with the factory test user env set.
- [ ] Commit as ghost-mann, push master, then run `eas update --branch preview`.

### Task 10: Report, go-live guide, draft PR

**Files:**
- Create `docs/post-harvest.md`. It covers:
  - the flow table
  - what was broken: each item gets its symptom, the live figure re-read today, its cause, and the fixing commit or the go-live step
  - go-live:
    - deploy upande_sensors main first
    - migrate
    - fill the Bins table
    - the stock reset (from `stock-rework.md`)
    - grant Coffee Receiver submit on Harvest Pickup
    - review the 31 Server Scripts, one line each: keep / disable / now in code
- Modify `README.md`: add a link.

- [ ] Re-read the live figures (REST GET only). Fill in the report.
- [ ] Run everything: `e2e_post_harvest.run`, `e2e_stock_flow.run`, test_harvest_week and the weighbridge tests.
- [ ] Push the branch to origin (Teddy's repo), `post-harvest`. Run `gh pr create --draft -R teddy5456/Upande_coffee --base upande_coffee --head post-harvest`, with the report as the body and no Claude footer.
