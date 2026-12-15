# Drying Take-offs Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every trip off the drying tables moves its stock at once, the Drying Assignment closes itself when its last table is off, and a tables board shows what is on every table.

**Architecture:**
- **The engine:** a new `post_harvest/takeoff.py` owns trips: `take_off`, `undo_trip`, and the "what is still on" maths.
  - Trips are rows in the DA's existing `early_removals` child table, with two new fields.
- **The two doors:** the dashboard (via `api/stockflowapi.py`) and the weighbridge handler `DryingRemoval`. Both call `take_off`.
- **The DA:** it stops being closed by people. Status is derived, and it submits itself after the trip that empties its last table.
- **The board:** extends the existing `api/post_harvest.tables()` data and replaces the Drying tab's table list on `www/coffee-dashboard.html`.
- **Live clean-up:** a bench-executed script with a dry run. It is NOT a migrate patch: the user must see the dry run first.

**Tech Stack:** Frappe/ERPNext v16, Python, plain JS in a www page, IntegrationTestCase tests run with `bench --site webstore.localhost run-tests`.

**Spec:** `docs/superpowers/specs/2026-12-15-drying-take-offs-design.md`

## Global Constraints

- upande_coffee only. Do not touch Sales Order, Sales Order Item, Delivery Note or roles.
- Build in a git worktree off `coffee-calendar-outgrowers`. Never switch the shared checkout's branch. Push only with `git push origin HEAD:upande_coffee`, and only when the user asks.
- Commits are authored by ghost-mann (`git -c user.name=ghost-mann -c user.email=<ghost-mann's email from git log>`). No Claude co-author line.
- Stock entries use the existing helpers in `drying_assignment.py`: `_new_entry`, `_parchment_row`, `_cancel_entry`, `apply_coffee_defaults`, warehouse `Coffee Settings.drying_tables_warehouse`. Item per type is `parchment.item_for_type(parchment.parchment_type_for(coffee_type))`.
- The trip wet-out rule (verbatim from the spec):
  - if the trip empties the **last** of that type's tables on this DA, everything still on the tables for that type goes out;
  - otherwise, wet kg equal to the trip's dry kg goes out, capped at what is still on the tables for that type.
- Refused: a submitted DA; a type not loaded; a type whose tables are all already empty; ticking a table not on this DA with this type or already empty; a bin failing `bins.check_targets`; concurrent trips on one DA (row lock).
- Warned, never refused: a type's total dry kg > its total wet kg.
- Coffee Settings `flag_table_after_days` (Int, label "Flag tables after (days)", default 21).
- The live clean-up never runs on migrate. Dry run is the default. Nothing on live is changed by this plan.

## Review Focus

1. A table holding two types (live table 151: P-Lite and P3): it is empty only when both types have been ticked empty. Ticking it empty for one type must not end the other type's wet coffee. → Task 1 test `test_two_types_on_one_table`.
2. A table shared by two DAs: emptying it for DA A leaves DA B's coffee on the table and the board. → Task 3 test `test_shared_table_stays_for_other_da`.
3. A weighbridge allocation cancelled while a later trip of the same type exists: refused, naming the later ticket. Otherwise the wet maths breaks. → Task 2 test `test_cancel_refused_while_later_trip_exists`.
4. A trip dated before the DA's start date, or in the future: refused. Otherwise stock posts before the coffee was loaded. → Task 1 test `test_trip_date_bounds`.
5. A DA's rows edited after a partial trip (no table emptied yet): the edit must not leave a type with less loaded wet kg than trips have already taken, and the load entry may not re-post once any trip exists. → Task 3 test `test_rows_locked_once_trips_exist`.

---

### Task 1: The trip engine

**Files:**
- Create: `upande_coffee/post_harvest/takeoff.py`
- Modify: `upande_coffee/upande_coffee/doctype/drying_early_removal/drying_early_removal.json`. Add `weighbridge_ticket` (Link → Weighbridge Ticket, read only) and `emptied_tables` (Small Text, read only, comma-separated table names).
- Test: `upande_coffee/tests/test_drying_takeoff.py`

**Interfaces:**
- Produces:
  - `take_off(assignment: str, coffee_type: str, dry_kg: float, target_bin: str, emptied_tables: list[str] | str = None, moisture_pct: float = None, posting_date: str = None, weighbridge_ticket: str = None) -> dict`
    - Returns `{"stock_entry", "wet_kg", "dry_kg", "closed_type": bool, "warnings": [str]}`.
    - `emptied_tables` may be a JSON string or a list.
  - `undo_trip(assignment: str, stock_entry: str) -> dict` returns `{"ok": 1}`.
  - `still_on(doc) -> dict[str, dict]`: per coffee type, `{"loaded_wet", "taken_wet", "remaining_wet", "tables_on": [table]}`.
  - `trips(doc) -> list`: early_removals rows.
- Consumes: the helpers named in Global Constraints. It also uses `DryingAssignment.save()` with `flags.ignore_permissions`.

- [ ] **Step 1: Write the failing tests**

  In `test_drying_takeoff.py` (IntegrationTestCase), build DAs with the `make_da` pattern from `weighbridge/test_weighbridge_allocation.py:772`. Extend it to take `[(table, type, debes)]` and two tables. Use `bin_qty` from the same file. Bins: `BIN 1 - KL`, with `frappe.db.delete("Coffee Bin Setting", {"parent": "Coffee Settings"})` in setUp so the bin-type check is off, except in the bin test.

```python
def test_partial_trip_moves_dry_into_bin_and_same_wet_out(self):
    da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])   # 500 + 500 kg wet
    r = take_off(da.name, "P1", 300, "BIN 1 - KL", [])
    assert bin_qty(P1, "BIN 1 - KL") == before + 300
    assert r["wet_kg"] == 300 and not r["closed_type"]
    assert still_on(reload(da))["P1"]["remaining_wet"] == 700

def test_closing_trip_takes_all_remaining_wet(self):
    # after the 300 trip, a 450 kg trip ticking both tables
    r = take_off(da.name, "P1", 450, "BIN 1 - KL", ["T_A", "T_B"])
    assert r["wet_kg"] == 700 and r["closed_type"]
    assert tables_store_qty(P1) == before_tables  # all 1000 wet gone

def test_trip_capped_at_remaining_wet(self):          # dry 1200 on 1000 wet, no table ticked
    r = take_off(da.name, "P1", 1200, "BIN 1 - KL", [])
    assert r["wet_kg"] == 1000 and r["warnings"]    # dry > wet warns

def test_refusals(self):
    # each in assertRaises(frappe.ValidationError):
    #   type not loaded ("P3"); table not on DA; table already emptied; submitted DA;
    #   a type whose tables are all already empty ("all ... already off")

def test_two_types_on_one_table(self):
    da = make_da2([("T_A", "P-Lite", 10), ("T_A", "P3", 10)])
    take_off(da.name, "P3", 80, "BIN 1 - KL", ["T_A"])
    assert still_on(reload(da))["P-Lite"]["tables_on"] == ["T_A"]
    assert frappe.db.get_value("Drying Table", "T_A", "status") == "Occupied"

def test_trip_date_bounds(self):   # before start_date, and tomorrow: both refused

def test_undo_restores_stock_and_tables(self):
    r = take_off(da.name, "P1", 450, "BIN 1 - KL", ["T_A"])
    undo_trip(da.name, r["stock_entry"])
    assert docstatus(r["stock_entry"]) == 2 and bin back to before
    assert "T_A" in still_on(reload(da))["P1"]["tables_on"]

def test_undo_newest_first(self):  # two P1 trips: undoing the first is refused, naming the second's entry

def test_bin_check_applies(self):  # a bin configured for P3 refuses a P1 trip (reuse bins test setup)

def test_dry_bigger_than_remaining_with_nothing_left_posts_receipt(self):
    # remaining wet 0 but a table still unticked: wet_out 0 → the entry is a Material Receipt of the dry kg
```

- [ ] **Step 2: Run them and confirm they fail.** Run `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_drying_takeoff`. Expected: ImportError on `upande_coffee.post_harvest.takeoff`.

- [ ] **Step 3: Add the two child fields and implement `takeoff.py`.**
  - Lock: `frappe.db.sql("select name from `tabDrying Assignment` where name=%s for update", assignment)` before reading.
  - Permission: `frappe.has_permission("Drying Assignment", "write", assignment, throw=True)`, unless `weighbridge_ticket` is given (the handler already runs with ignore_permissions).
  - Date: must be ≥ DA `start_date` and ≤ today.
  - Entry: one Repack posted at `posting_time="14:00:00"`. Source row: `drying_tables_warehouse`, wet_out of the type's item. Target row: `_parchment_row(item, dry_kg, t_warehouse=target_bin)`. If wet_out is 0, use a Material Receipt with only the target row.
  - Records: one `early_removals` row with `drying_table` = first emptied table or blank, `wet_kg` = wet_out. Set `moved_to_bin = 1` on the `table_assignments` rows whose (table, type) were emptied.
  - Afterwards: `_refresh_drying_table` for each emptied table.
  - Return `closed_type`. Task 3 adds the DA's self-close.

- [ ] **Step 4: Run the tests and confirm they pass.** Same command. Expected: OK.

- [ ] **Step 5: Commit.** `git commit -m "Drying: trips off the tables move stock at once"`

---

### Task 2: The weighbridge door

**Files:**
- Modify: `upande_coffee/weighbridge/handlers.py:176-237`, class `DryingRemoval`.
- Modify: `upande_coffee/upande_coffee/doctype/coffee_weighbridge_allocation_row/coffee_weighbridge_allocation_row.json`. Add `emptied_tables` (Small Text, label "Tables now empty", `depends_on: eval:parent.handler=='Coffee Drying Removal'`, or the form JS equivalent).
- Modify: `coffee_weighbridge_allocation.json`. Hide `last_load` (`hidden: 1`); keep the column.
- Modify: `coffee_weighbridge_allocation.js`. Add a table picker for the row's `emptied_tables`: a multi-select of `takeoff.still_on(da)[type].tables_on`, via a whitelisted `stockflowapi.tables_on(assignment, coffee_type)`.
- Test: `upande_coffee/weighbridge/test_weighbridge_allocation.py`. Rewrite `test_drying_removal_submits_da_when_all_types_off`, `test_drying_removal_leaves_da_open_while_a_type_is_on_the_tables`, `test_self_submitted_da_reverses_da_first_then_allocation` and `test_two_types_on_one_item_both_must_come_off` to the trip model (no `last_load`; tick tables).

**Interfaces:**
- Consumes: `take_off`, `undo_trip`, `still_on` (Task 1).
- Produces: `stockflowapi.tables_on(assignment: str, coffee_type: str) -> list[str]`.

- [ ] **Step 1: Write and rewrite the tests.**

```python
def test_drying_trip_moves_stock_on_submit(self):
    da = make_da(["P1"]); t = push_ticket("Tables → storage bins", 3200, 2500)  # 700
    alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": ""}],
          drying_assignment=da.name).submit()
    assert bin_qty(P1, "BIN 1 - KL") == before + 700; da.reload(); assert da.docstatus == 0

def test_drying_trip_ticking_last_table_closes_da(self):   # emptied_tables = da's table → da.docstatus == 1

def test_cancel_allocation_undoes_its_trip(self):        # cancel → entry cancelled, bin back

def test_cancel_refused_while_later_trip_exists(self):
    # two tickets, same type; cancelling the first raises ValidationError containing the second ticket's name

def test_drying_removal_refuses_type_not_on_tables(self):  # keep as is

def test_trip_refused_when_type_all_off(self):           # after closing trip, a third ticket for P1 is refused, message names the DA
```

- [ ] **Step 2: Run them and confirm they fail.** Run `bench --site webstore.localhost run-tests --module upande_coffee.weighbridge.test_weighbridge_allocation`. Expected: the new and rewritten tests fail. `test_auto_allocated_internal_intake_is_submitted` and `test_print_defaults_seed_logo_once` were already failing before this work; leave them alone.

- [ ] **Step 3: Implement.**
  - `validate`: keep the existing checks, minus the removal-mode check. Each row needs coffee_type, qty_kg and warehouse.
  - `on_submit`: call `take_off(..., weighbridge_ticket=alloc.ticket)` once per row, and store the returned entry on the allocation (`alloc.stock_entry` holds the first; the rest are found by ticket).
  - `on_cancel`: if the DA was cancelled, do nothing. If it was submitted, refuse with the existing message "{0} is submitted; cancel it first." Otherwise call `undo_trip` for each early_removals row carrying this ticket. `undo_trip`'s newest-first refusal names the later trip's `weighbridge_ticket` when it has one.
  - Delete `_all_off` and the `last_load` logic.

- [ ] **Step 4: Run the tests and confirm they pass.** Same command. Expected: only the two failures from before remain.

- [ ] **Step 5: Commit.** `git commit -m "Weighbridge: a tables-to-bins trip is a drying take-off"`

---

### Task 3: The DA closes itself; status derived; old removal routes retired

**Files:**
- Modify: `upande_coffee/upande_coffee/doctype/drying_assignment/drying_assignment.py`:
  - `_check_moved_tables`
  - `_validate_tables` (the Completed branch)
  - `sync_tables_stock`
  - `before_submit`
  - `on_submit_create_repack`
  - `_refresh_drying_table`
  - `table_contents`
  - delete `move_table_to_bin` and `undo_table_move`
- Modify: `upande_coffee/post_harvest/takeoff.py` (call the self-close at the end of `take_off`).
- Modify: `upande_coffee/post_harvest/moisture.py:open_assignment` only if it relied on `drying_status`.
- Modify: `drying_assignment.json`. Make `drying_status` read only. For `completed_drying`, `removal_mode`, `full_batch_final_weight`, `full_batch_target_bin`, `full_batch_bin_entries`, `table_removals` and `type_removals`, set `depends_on: eval:doc.docstatus==1 && doc.removal_mode`, so they show only on submitted history. Label `early_removals` "Trips off the tables" and make it read only.
- Modify: `drying_assignment.js`. Remove buttons and handlers for the retired fields, if there are any.
- Test: `upande_coffee/tests/test_drying_takeoff.py` (append).

**Interfaces:**
- Consumes: Task 1.
- Produces: `takeoff.close_if_done(doc) -> bool`.
  - When `still_on` has no `tables_on` left for any type, it sets `end_date` to the latest trip `posting_date`, `drying_status` "Completed" and `completed_drying` 1, then submits with ignore_permissions. Returns True if it submitted.

- [ ] **Step 1: Write the failing tests.**

```python
def test_last_trip_submits_da_without_new_entry(self):
    da = make_da2([("T_A","P1",50)]); r = take_off(da.name,"P1",400,"BIN 1 - KL",["T_A"])
    da.reload(); assert da.docstatus == 1 and da.end_date == r_date and not da.linked_repack_entry
    assert count_stock_entries_for(da) == 2      # load + the one trip

def test_cancel_submitted_da_reverses_all_trips(self):   # every trip entry + load entry cancelled, bins back

def test_manual_submit_refused_while_coffee_on_tables(self):
    with assertRaisesRegex(ValidationError, "still on"): da.submit()

def test_completed_status_does_not_free_tables(self):
    # an old-style draft with drying_status="Completed" set directly (db_set): table stays Occupied, table_contents lists it

def test_rows_locked_once_trips_exist(self):
    # partial trip (no table ticked) then change debes on that type's row → ValidationError; load entry unchanged

def test_shared_table_stays_for_other_da(self):
    # DA A and DA B on T_A; A's closing trip ticks T_A → T_A still Occupied with B's debes
```

- [ ] **Step 2: Run them and confirm they fail.** Run `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_drying_takeoff`.

- [ ] **Step 3: Implement.**
  - "Moved" now means a table/type row has `moved_to_bin`.
  - With any live trip:
    - the load entry is frozen (generalise the existing `sync_tables_stock` throw from `moved_tables()` to "any trip");
    - rows of moved tables can't change;
    - a type's loaded wet may not drop below its taken wet.
  - `before_submit`: refuse "Coffee is still on the tables: …" while `still_on` lists any table.
  - `on_submit_create_repack`: post nothing when trips exist. Keep the legacy body only for a DA with removal rows and no trips (submitted history and amend paths).
  - `on_cancel_reverse_repack` already cancels the early entries; keep it.
  - Drop `drying_status != 'Completed'` from the occupancy and `table_contents` SQL.

- [ ] **Step 4: Run Tasks 1 and 3 tests plus the weighbridge module and confirm they pass.** Run both commands. Expected: OK, except the two failures from before in the weighbridge module.

- [ ] **Step 5: Commit.** `git commit -m "Drying Assignment closes itself after its last trip"`

---

### Task 4: Tables board on the Drying tab

**Files:**
- Modify: `upande_coffee/api/post_harvest.py:tables()`. Per table, add:
  - `wet_kg`: remaining wet of the lines on it;
  - `coming_off`: a trip has taken some of a type on it and it isn't ticked empty;
  - `off_today`: `[{"coffee_type", "bin", "dry_kg"}]` from trips today that emptied it;
  - `over_limit`: `days > flag_table_after_days`.

  Add a top-level summary via a new `tables_summary()`: `wet_on_tables_kg`, `tables_with_coffee`, `dry_into_bins_today_kg`, `tables_over_limit`.
- Modify: `upande_coffee/api/stockflowapi.py`. Replace `move_table_to_bin` and `undo_table_move` with whitelisted `take_off(...)` (POST) and `undo_trip(assignment, stock_entry)` (POST), plus `tables_on` from Task 2.
- Modify: `coffee_settings.json`. Add `flag_table_after_days` (Int, default 21, label "Flag tables after (days)") next to `target_moisture_pct`.
- Modify: `upande_coffee/www/coffee-dashboard.html`. In the Drying tab:
  - replace the `d-kpis` cards and `renderDryingTables`/`openTableMove` with the board: KPI line, then a tile grid;
  - tile colours: blue = drying, amber = coming off, red = over limit, green = off today, grey = empty;
  - a tile shows table, type(s), "day N", wet kg;
  - tapping a tile opens the trip form: DA, type, debes, wet kg, load date, the type's tables still on as unticked checkboxes, dry kg, bin (from `post_harvest.bins()`), moisture %, Save → `stockflowapi.take_off`, and "Undo" on today's trips;
  - the moisture-readings and assignments lists stay.
- Test: `upande_coffee/tests/test_drying_takeoff.py` (append API tests).
- Browser check: the Playwright pattern in `/tmp/claude-1000/s/411073215222/scratchpad/walk/lib.py`, if it still exists; otherwise a short script logging in as a Coffee Harvest Manager test user.

**Interfaces:**
- Consumes: Tasks 1 and 3.
- Produces: the board JSON keys above, used by the dashboard JS only.

- [ ] **Step 1: Write the failing API tests.**

```python
def test_tables_payload_board_fields(self):
    da = make_da2([("T_A","P1",50),("T_B","P1",50)]); take_off(da.name,"P1",300,"BIN 1 - KL",["T_A"])
    rows = {r["table"]: r for r in post_harvest.tables()}
    assert rows["T_A"]["off_today"][0]["bin"] == "BIN 1 - KL" and rows["T_A"]["debes"] == 0
    assert rows["T_B"]["coming_off"] is True       # P1 has trips taken and T_B is not ticked empty
    assert post_harvest.tables_summary()["dry_into_bins_today_kg"] >= 300

def test_over_limit_uses_setting(self):   # start_date 22 days ago, setting 21 → over_limit True; setting 30 → False
```

  Note: `coming_off` is per table/type. It is True when the type on that table has trips taken (`taken_wet > 0`) and the table isn't emptied. So in this test T_B is `coming_off` True. Assert True.

- [ ] **Step 2: Run them and confirm they fail.**

- [ ] **Step 3: Implement the API, the setting and the board.** Restart `systemctl --user restart coffee-bench-web.service` after Python changes. Bench serve on :8012 runs with --noreload.

- [ ] **Step 4: Run the tests, then the browser check.** As a Coffee Harvest Manager user on webstore.localhost:
  - open /coffee-dashboard → Drying;
  - make a partial trip on a two-table DA, then a closing trip;
  - check that the tile colours change (amber, then green), the bin grows, and the DA ends up submitted;
  - undo the closing trip, check the DA is back in draft and the tile amber, then redo it.

  Screenshot each step.

- [ ] **Step 5: Commit.** `git commit -m "Coffee dashboard: drying tables board with take-offs"`

---

### Task 5: Live draft clean-up script (dry run by default)

**Files:**
- Create: `upande_coffee/post_harvest/cleanup_drafts.py`
- Test: `upande_coffee/tests/test_drying_cleanup.py`

**Interfaces:**
- Consumes: `take_off`, `close_if_done`.
- Produces: `run(dry_run: int = 1) -> dict`. It returns `{"deleted": [da], "converted": [{"da", "trips": [{"type","date","kg","bin","entry"}]}], "skipped": [{"da","reason"}], "left_on_tables": [{"da","type","tables"}]}` and prints a readable table. Usage: `bench --site <site> execute upande_coffee.post_harvest.cleanup_drafts.run --kwargs "{'dry_run': 0}"`.

- [ ] **Step 1: Write the failing tests.**

```python
def test_dry_run_posts_nothing(self):          # stuck DA with type_removals → report lists the trip; no Stock Entry created; DA unchanged
def test_converts_type_removals_to_trips(self):
    # draft: P1+P3+P2 loaded, type_removals P1→BIN 1, P3→BIN 1, drying_status Completed, end_date set
    # run(0): two trips on end_date, P1/P3 tables emptied, P2 left_on_tables, drying_status "In Progress", docstatus 0
def test_all_types_removed_submits(self):      # every type had a removal row → DA submitted
def test_empty_old_draft_deleted(self):        # start_date < 2026-12-01, no load_stock_entry, total_initial_weight_kg 0 → deleted
def test_failing_da_skipped_untouched(self):   # bin check fails → in skipped with reason; DA and stock unchanged (savepoint rollback per DA)
def test_stops_if_other_removal_modes_present(self):  # a draft with table_removals rows → raises before touching anything
```

- [ ] **Step 2: Run them and confirm they fail.** Run `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_drying_cleanup`.

- [ ] **Step 3: Implement.**
  - Wrap each DA in `frappe.db.savepoint` and roll back on any exception, recording it under `skipped`.
  - Trip date: `end_date`, or `getdate(modified)`.
  - Saves use `flags.ignore_validate` only for the capacity re-check. Set a flag `doc.flags.skip_capacity` that `_validate_tables` honours; don't skip all of validation.
  - Clear `type_removals` after converting.
  - No `frappe.db.commit()` when `dry_run`.

- [ ] **Step 4: Run the tests and confirm they pass.**

- [ ] **Step 5: Commit.** `git commit -m "Drying: one-off clean-up of stuck draft assignments (dry run by default)"`

---

### Task 6: Dev end-to-end scripts and the full check

**Files:**
- Modify: `upande_coffee/dev/e2e_post_harvest.py`, `upande_coffee/dev/e2e_stock_flow.py`, `upande_coffee/dev/e2e_weighbridge_movements.py`. Replace the Completed/removal-mode/`last_load` steps with `take_off` trips. Keep their other checks.

- [ ] **Step 1: Update the three scripts.**
- [ ] **Step 2: Run each from `sites/`** with `../env/bin/python ../apps/upande_coffee/upande_coffee/dev/<script>.py` (how they are run today: check each file's header). Expected: all checks pass and no test documents are left.
- [ ] **Step 3: Run the full module set.** That is `upande_coffee.tests.test_drying_takeoff`, `upande_coffee.tests.test_drying_cleanup`, `upande_coffee.weighbridge.test_weighbridge_allocation`, `upande_coffee.tests.test_coffee_contracts` and `upande_coffee.tests.test_journey_estate`. Expected: OK apart from the two failures from before.
- [ ] **Step 4: Commit.** `git commit -m "Dev e2e scripts follow drying trips"`
