# Estate Coffee Sales (Held Lots) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Endebess sells estate clean coffee to buyers as contracts: lots (outturn × grade batches) are allocated at a per-kg grade price onto a Sales Order that reserves those exact batches, and trucks are loaded from the held lots into Delivery Notes printed in the March dispatch-note layout.

**Architecture:** A contract is one or more Sales Orders (one per allocation round) sharing `custom_coffee_contract`, flagged `custom_coffee_sale`. Each row is one lot and is held by a Stock Reservation Entry based on Serial and Batch with that one batch; the reservation is the only place the lot is recorded (Sales Order Item gets no fields). Trucks are Delivery Notes mapped from the contract's orders with ERPNext's reserved-stock mapping. All server logic lives in `upande_coffee/api/contractapi.py`; UI is a new "Estate Sales" view in `www/coffee-dashboard.html`.

**Tech Stack:** Frappe/ERPNext v16 (Stock Reservation Entry, `erpnext.selling.doctype.sales_order.sales_order.make_delivery_note`), Python, vanilla JS in the www dashboard page, Jinja print format.

**Spec:** `docs/superpowers/specs/2026-12-15-estate-coffee-sales-held-lots-design.md` (read it first).

## Global Constraints

- Price is **per kg**, per grade, entered and stored as is (no conversion).
- Adding lots later = a **new Sales Order per round**, same `custom_coffee_contract`; never edit a submitted contract order's rows. Hide ERPNext "Update Items" on contract orders.
- **Coffee Harvest Manager** allocates, releases and loads trucks; tests that check behaviour run as a Coffee Harvest Manager user, not Administrator.
- Currency always from the buyer (party account currency); live default currency is KES. Never rely on the site default.
- Only **estate** lots (`ownership.outturn_owners` has `estate`) in the estate clean store (`Coffee Settings.milled_store_warehouse`).
- Batch name of a lot = `{outturn}-{grade item_code}`; bag kg = `Coffee Settings.bag_weight_kg` (60).
- Contract orders carry the Endebess business unit but must never get a header `custom_outturn_number`, service/charge rows, or appear in booking / intake / weighbridge party lists.
- **Sales Order is shared and sensitive** (7,703 Roses orders vs 48 coffee in 90 days on live). Sales Order Item: **no new fields**. Sales Order header: only `custom_coffee_sale` and `custom_coffee_contract`, inside the existing Coffee tab (`custom_endebess_tab`), `depends_on` = `custom_fields._GATE_HDR`, added to `TAB_FIELDS` in `public/js/sales_order.js`. Delivery Note header: only `custom_dispatch_permit` and `custom_dispatch_destination`, `insert_after` `weighbridge_ticket`, `depends_on` = `_GATE_HDR`. No permission change to any non-coffee role.
- Every hook that runs for all Sales Orders / Delivery Notes exits first for non-coffee documents with no DB reads (SO: inside `sync_endebess_service_items` after its existing non-Endebess exit; DN: return unless a row has `custom_outturn_number`).
- A lot's outturn is read from the batch name: `batch.rsplit("-" + item_code, 1)[0]` (batch = `{outturn}-{item_code}`; item codes contain spaces and no fixed prefix, so never split on the first `-`).
- Do not reuse removed legacy DN fieldnames (`custom_movement_permit_number`, `custom_coffee_driver_name`, `custom_coffee_number_plate`, `custom_coffee_transporter`). New DN fields: `custom_dispatch_permit`, `custom_dispatch_destination`; vehicle and driver use standard `vehicle_no`, `driver_name`.
- Stock Settings: `enable_stock_reservation` = 1; leave `auto_reserve_stock` = 0.
- Repo: `apps/upande_coffee` (remote `origin` = teddy5456/Upande_coffee, branch `upande_coffee`). Do not switch the checkout's branch (another session tests there); commit on the current branch, author ghost-mann, no Claude co-author line.
- Bench site for tests: `webstore.localhost`. Run tests with `bench --site webstore.localhost run-tests --module <module>`. Two failures in `upande_coffee.weighbridge.test_weighbridge_allocation` pre-exist; ignore them.
- Before every push that touches `www/coffee-dashboard.html`, syntax-check its script (a missing quote blanks the page).

## Review Focus

1. Two people allocate the same lot at once, or more kg than is free → the second allocation fails with the lot named, nothing half-created (Task 2 test `test_allocate_more_than_free_refused`).
2. Truck line with pockets ≥ bag kg, or bags × 60 + pockets above what is still held → refused, lot named (Task 4 test `test_truck_over_held_refused`).
3. USD buyer while the site default is KES → order and truck in USD at the buyer's rate (Task 2 test `test_usd_buyer_gets_usd_order`, Task 4 test `test_truck_in_contract_currency`).
4. Released kg after a truck already took part of the lot → row short-closed, contract balance right, lot free for others (Task 3 test `test_release_after_partial_truck`).
5. The app's own stock moves out of the estate store (outturn cancel, `stock_reset`) while a lot is held → message names the contract and buyer (Task 3 test `test_held_lot_blocks_outturn_cancel_with_contract_name`).

---

### Task 1: Contract fields, settings, permissions, and the booking guard

**Files:**
- Modify: `upande_coffee/custom_fields.py` (add fields to the dict in `create_coffee_custom_fields`)
- Create: `upande_coffee/sales/__init__.py`, `upande_coffee/sales/setup.py`
- Modify: `upande_coffee/hooks.py` (`after_migrate` list: add `"upande_coffee.sales.setup.after_migrate"`)
- Modify: `upande_coffee/selling_hooks.py` (`sync_endebess_service_items`: return first when `doc.get("custom_coffee_sale")`)
- Modify: `upande_coffee/public/js/sales_order.js` (add the 2 header fields to `TAB_FIELDS`; on refresh of a contract order: remove "Update Items")
- Create: `upande_coffee/public/js/sales_order_reservation.js`; Modify: `upande_coffee/hooks.py` `doctype_js["Sales Order"]` → list `["public/js/sales_order.js", "public/js/sales_order_reservation.js"]`
- Test: `upande_coffee/tests/test_coffee_contracts.py`

**Interfaces:**
- Produces fields: Sales Order `custom_coffee_sale` (Check, read only) and `custom_coffee_contract` (Data, read only), both inside the Coffee tab with `_GATE_HDR`; Delivery Note `custom_dispatch_permit` (Data), `custom_dispatch_destination` (Data), after `weighbridge_ticket`, `_GATE_HDR`. Nothing on Sales Order Item or Delivery Note Item.
- Produces `sales_order_reservation.js`: on Sales Order `refresh` (and after the standard buttons are drawn: run in `refresh` with `setTimeout(..., 0)`), `frm.remove_custom_button(__("Reserve"), __("Stock Reservation"))` and `__("Unreserve")` on every order; also `__("Reserved Stock")` unless `frm.doc.custom_coffee_sale`; hide `reserve_stock` on the order and on the items grid (`frm.set_df_property("reserve_stock", "hidden", 1)`, `frm.fields_dict.items.grid.update_docfield_property("reserve_stock", "hidden", 1)`) on every order. No server calls, no doc mutation.
- Produces `upande_coffee.sales.setup.after_migrate() -> None`: calls `ensure_stock_reservation()` (sets Stock Settings `enable_stock_reservation` = 1 only) and `ensure_permissions()` (Coffee Harvest Manager: Sales Order read/write/create/submit/cancel; Stock Reservation Entry read/write/create/submit/cancel; Delivery Note read/write/create/submit; via `frappe.permissions.add_permission` + `update_permission_property`, skipping roles that don't exist, idempotent like `weighbridge.setup.ensure_permissions`).
- Produces helper in `api/contractapi.py` (created here, filled in Task 2): `lot_outturn(batch: str, item_code: str) -> str` per the Global Constraints rule.
- Produces test helpers in `test_coffee_contracts.py` (later tasks reuse them): `estate_outturn() -> str` (first submitted estate Outturn Statement, `skipTest` if none), `make_lot(outturn: str, item_code: str, kg: float) -> str` (ensures Batch `{outturn}-{item_code}`, receives `kg` of it into the estate clean store by Material Receipt, returns batch name), `buyer(currency="USD") -> str` (customer with a party account in that currency for the store's company), `harvest_manager() -> str` (enabled user with Coffee Harvest Manager role, created if missing).

- [ ] **Step 1: Write the failing tests**

```python
class TestContractSetup(IntegrationTestCase):
    def test_fields_exist(self):
        for dt, f in [("Sales Order", "custom_coffee_sale"), ("Sales Order", "custom_coffee_contract"),
                      ("Delivery Note", "custom_dispatch_permit"), ("Delivery Note", "custom_dispatch_destination")]:
            self.assertTrue(frappe.get_meta(dt).has_field(f), f"{dt}.{f}")
            self.assertIn("endebess", frappe.get_meta(dt).get_field(f).depends_on or "")
        self.assertFalse([f for f in frappe.get_all("Custom Field", filters={"dt": ["in", ["Sales Order Item", "Delivery Note Item"]]}, pluck="fieldname")
                          if f in ("custom_coffee_sale", "custom_coffee_contract", "custom_lot_batch", "custom_released_kg")])

    def test_contract_fields_in_coffee_tab(self):
        meta = frappe.get_meta("Sales Order"); names = [d.fieldname for d in meta.fields]
        tab = names.index("custom_endebess_tab")
        self.assertGreater(names.index("custom_coffee_contract"), tab)
        self.assertGreater(names.index("custom_coffee_sale"), tab)

    def test_roses_order_untouched(self):
        so = <draft Sales Order, business_unit "Roses", one ordinary item>; so.insert()
        self.assertFalse(so.get("custom_coffee_sale")); self.assertFalse(so.get("custom_coffee_contract"))
        self.assertEqual(len(so.items), 1)

    def test_lot_outturn(self):
        self.assertEqual(contractapi.lot_outturn("10EM0001-Coffee Grade AB", "Coffee Grade AB"), "10EM0001")
        self.assertEqual(contractapi.lot_outturn("99EM0001-1-Coffee Grade AA", "Coffee Grade AA"), "99EM0001-1")

    def test_stock_reservation_on_auto_off(self):
        after_migrate()
        self.assertEqual(frappe.db.get_single_value("Stock Settings", "enable_stock_reservation"), 1)
        self.assertEqual(frappe.db.get_single_value("Stock Settings", "auto_reserve_stock"), 0)

    def test_harvest_manager_can_create_orders_and_reservations(self):
        u = harvest_manager()
        self.assertTrue(frappe.has_permission("Sales Order", "submit", user=u))
        self.assertTrue(frappe.has_permission("Stock Reservation Entry", "create", user=u))

    def test_contract_order_is_not_a_booking(self):
        so = <draft Sales Order: customer buyer(), business_unit "Endebess Coffee", custom_coffee_sale=1,
              one row grade item qty 10 rate 5, warehouse estate store>; so.insert()
        self.assertFalse(so.get("custom_outturn_number"))
        self.assertEqual([i.item_code for i in so.items], [<the grade item>])  # no charge rows added
        self.assertNotIn(so.name, [b["name"] for b in bookingapi.list_bookings(limit=500)])
```

- [ ] **Step 2: Run to verify they fail**

Run: `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_coffee_contracts`
Expected: FAIL (fields missing, `upande_coffee.sales.setup` not importable).

- [ ] **Step 3: Implement fields, `sales/setup.py`, hook entries, guard, `lot_outturn`, both JS changes; run `bench --site webstore.localhost migrate`**

- [ ] **Step 4: Run tests to verify they pass**

Run: same command. Expected: PASS (7 tests). Then in the browser on webstore.localhost, as a Roses user and as a Coffee Harvest Manager, open a submitted Roses Sales Order and a submitted contract order: Roses order shows no Stock Reservation buttons and no Reserve Stock tick, its form otherwise unchanged; contract order shows only Stock Reservation → Reserved Stock.

- [ ] **Step 5: Commit**

```bash
git add upande_coffee/custom_fields.py upande_coffee/sales upande_coffee/hooks.py upande_coffee/selling_hooks.py upande_coffee/public/js/sales_order.js upande_coffee/public/js/sales_order_reservation.js upande_coffee/api/contractapi.py upande_coffee/tests/test_coffee_contracts.py
git commit -m "Estate sales: 2 contract fields in the Coffee tab, reservation on but its buttons hidden outside coffee, contracts are not bookings"
```

---

### Task 2: Estate lots and allocation (contract order + exact batch holds)

**Files:**
- Create: `upande_coffee/api/contractapi.py`
- Test: `upande_coffee/tests/test_coffee_contracts.py`

**Interfaces:**
- Consumes: Task 1 fields and helpers.
- Produces (all `@frappe.whitelist()`, POST for writes):
  - `estate_lots() -> list[dict]`: every batch with stock > 0 in the estate clean store whose outturn is estate-owned; keys `batch, outturn, item_code, grade, in_store_kg, held_kg, free_kg, held_for` where `held_for = [{"contract", "customer", "sales_order", "kg"}]` from submitted, uncancelled Stock Reservation Entries (sum of each `sb_entries` row's `qty - delivered_qty` for that batch).
  - `row_lot(so_detail: str) -> dict`: `{"batch", "outturn", "item_code", "held_kg", "delivered_kg"}` from the row's submitted Stock Reservation Entries (sum over `sb_entries`). Every later function gets a row's lot from here.
  - `buyer_contracts(customer: str) -> list[dict]`: `{"contract", "currency", "orders": [names]}` for the buyer's contract orders.
  - `next_contract_ref(customer: str) -> str`: `"{first 4 letters of customer, upper, letters only}-{season year}-{n}"`, n = 1 + count of that buyer's distinct contracts that season.
  - `allocate(customer: str, contract: str, prices: dict[str, float], lots: list[dict]) -> str`: `prices` maps grade item_code → rate per kg; `lots` items `{"batch": str, "kg": float}`. Creates and submits one Sales Order (`custom_coffee_sale=1`, `custom_coffee_contract=contract`, currency = buyer's party account currency for the store's company, conversion rate from the exchange rate on today, business unit "Endebess Coffee", farm / cost centre via `journeyapi._stamp`), one row per lot (item = batch's item, qty = kg, uom Kilogram, conversion_factor 1, rate = prices[item], warehouse = estate store, description `"{grade} - outturn {outturn}"`; no custom row fields), then submits one Stock Reservation Entry per row: `voucher_type "Sales Order"`, `voucher_no`, `voucher_detail_no`, `reservation_based_on "Serial and Batch"`, `reserved_qty = kg`, `sb_entries = [{"batch_no": batch, "qty": kg, "warehouse": store}]`. Returns the Sales Order name. Locks the lots' Batch rows (`select ... for update`) before checking free kg; any lot over its free kg or not estate → `frappe.throw` naming the batch, nothing created. A grade with no price → throw naming the grade.

- [ ] **Step 1: Write the failing tests**

```python
class TestAllocate(IntegrationTestCase):
    def test_estate_lots_lists_free_kg(self):
        b = make_lot(estate_outturn(), GRADE, 300)
        lot = next(l for l in contractapi.estate_lots() if l["batch"] == b)
        self.assertEqual((lot["in_store_kg"], lot["held_kg"], lot["free_kg"]), (300, 0, 300))

    def test_allocate_holds_exact_batch_as_harvest_manager(self):
        b = make_lot(estate_outturn(), GRADE, 300); c = buyer()
        frappe.set_user(harvest_manager())
        so = frappe.get_doc("Sales Order", contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 200}]))
        self.assertEqual((so.docstatus, so.custom_coffee_sale, so.custom_coffee_contract), (1, 1, "TEST-1"))
        self.assertEqual((so.items[0].qty, so.items[0].rate), (200, 4.5))
        sre = frappe.get_all("Stock Reservation Entry", filters={"voucher_no": so.name, "docstatus": 1}, pluck="name")
        self.assertEqual(len(sre), 1)
        self.assertEqual([(e.batch_no, e.qty) for e in frappe.get_doc("Stock Reservation Entry", sre[0]).sb_entries], [(b, 200)])
        lot = next(l for l in contractapi.estate_lots() if l["batch"] == b)
        self.assertEqual((lot["held_kg"], lot["free_kg"]), (200, 100))

    def test_allocate_more_than_free_refused(self):
        b = make_lot(estate_outturn(), GRADE, 300); c = buyer()
        contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 200}])
        n = frappe.db.count("Sales Order")
        with self.assertRaisesRegex(frappe.ValidationError, b):
            contractapi.allocate(buyer("KES"), "TEST-2", {GRADE: 4.5}, [{"batch": b, "kg": 150}])
        self.assertEqual(frappe.db.count("Sales Order"), n)

    def test_usd_buyer_gets_usd_order(self):
        # site default currency forced to KES inside the test (rolled back), as on live
        frappe.db.set_default("currency", "KES")
        so = frappe.get_doc("Sales Order", contractapi.allocate(buyer("USD"), "TEST-1", {GRADE: 4.5},
                            [{"batch": make_lot(estate_outturn(), GRADE, 100), "kg": 100}]))
        self.assertEqual(so.currency, "USD")

    def test_grade_without_price_refused(self):
        b = make_lot(estate_outturn(), GRADE, 100)
        with self.assertRaisesRegex(frappe.ValidationError, GRADE):
            contractapi.allocate(buyer(), "TEST-1", {}, [{"batch": b, "kg": 50}])

    def test_next_contract_ref(self):
        self.assertRegex(contractapi.next_contract_ref(buyer()), r"^[A-Z]{1,4}-\d{4}-\d+$")
```

- [ ] **Step 2: Run to verify they fail**

Run: `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_coffee_contracts`
Expected: FAIL (`contractapi` missing).

- [ ] **Step 3: Implement `estate_lots`, `buyer_contracts`, `next_contract_ref`, `allocate` in `api/contractapi.py`**

- [ ] **Step 4: Run tests to verify they pass**

Run: same. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add upande_coffee/api/contractapi.py upande_coffee/tests/test_coffee_contracts.py
git commit -m "Estate sales: estate lots, allocate a contract round holding exact batches"
```

---

### Task 3: Contract status, releasing held kg, and naming the contract when a hold blocks a move

**Files:**
- Modify: `upande_coffee/api/contractapi.py`
- Modify: `upande_coffee/upande_coffee/doctype/outturn_statement/outturn_statement.py` (before cancel), `upande_coffee/stock_reset.py` (before posting moves out of the estate store)
- Test: `upande_coffee/tests/test_coffee_contracts.py`

**Interfaces:**
- Consumes: Task 2 `allocate`.
- Produces:
  - `contract_status(contract: str) -> dict`: `{"contract", "customer", "currency", "orders": [...], "lots": [{"sales_order", "so_detail", "batch", "outturn", "grade", "rate", "held_kg", "dispatched_kg", "released_kg", "left_kg"}], "grades": [{"grade", "rate", "kg", "value"}], "done": bool}`. `held_kg` = row qty; `dispatched_kg` = row `delivered_qty`; `released_kg` = qty closed by release; `left_kg = held_kg - dispatched_kg - released_kg`. `done` when every lot's `left_kg` ≤ 0.001.
  - `release_lot(so_detail: str, kg: float | None = None) -> dict` (POST): releases `kg` (default all that is left) of one lot: cancels that row's Stock Reservation Entry and, if kg remains, submits a new one for the remainder on the same batch. Released kg is derived, not stored: `released_kg = row qty - delivered_qty - kg still reserved` (no field on Sales Order Item). When a row's left kg reaches 0 and every row is done, set the order status to Closed via `erpnext.selling.doctype.sales_order.sales_order.update_status("Closed", name)`. Returns `contract_status(contract)`.
  - `held_lots_message(batches: list[str]) -> str | None`: "Held for {customer} on contract {contract} ({sales_order}): {batch} {kg} kg, …" or None. Called by outturn cancel and stock_reset before they move stock; they `frappe.throw` it when not None.

- [ ] **Step 1: Write the failing tests**

```python
class TestContractStatus(IntegrationTestCase):
    def test_status_after_allocate(self):
        <allocate 200 kg of lot b at 4.5>
        st = contractapi.contract_status("TEST-1")
        self.assertEqual([(l["held_kg"], l["dispatched_kg"], l["left_kg"]) for l in st["lots"]], [(200, 0, 200)])
        self.assertEqual(st["grades"], [{"grade": <grade name>, "rate": 4.5, "kg": 200, "value": 900}])

    def test_release_part_frees_it(self):
        <allocate 200 of b>; contractapi.release_lot(<so_detail>, 50)
        lot = <estate_lots entry for b>
        self.assertEqual((lot["held_kg"], lot["free_kg"]), (150, <in_store - 150>))
        self.assertEqual(contractapi.contract_status("TEST-1")["lots"][0]["left_kg"], 150)

    def test_release_after_partial_truck(self):
        <allocate 200 of b>; <submit a truck from Task 4's load_truck for 120 kg — if Task 4 not built yet, a DN made with make_delivery_note(..., for_reserved_stock=1) for 120>
        st = contractapi.release_lot(<so_detail>)
        self.assertEqual((st["lots"][0]["dispatched_kg"], st["lots"][0]["released_kg"], st["lots"][0]["left_kg"]), (120, 80, 0))
        self.assertTrue(st["done"])
        self.assertEqual(frappe.db.get_value("Sales Order", <so>, "status"), "Closed")

    def test_held_lot_blocks_outturn_cancel_with_contract_name(self):
        <allocate lot of outturn o>
        msg = contractapi.held_lots_message([b])
        self.assertIn("TEST-1", msg); self.assertIn(<buyer>, msg)
```

- [ ] **Step 2: Run to verify they fail**

Run: `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_coffee_contracts`
Expected: FAIL (`contract_status` missing).

- [ ] **Step 3: Implement `contract_status`, `release_lot`, `held_lots_message`, and the two callers**

- [ ] **Step 4: Run tests to verify they pass**

Run: same. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add upande_coffee/api/contractapi.py upande_coffee/upande_coffee/doctype/outturn_statement/outturn_statement.py upande_coffee/stock_reset.py upande_coffee/tests/test_coffee_contracts.py
git commit -m "Estate sales: contract status, release held kg, holds named when they block a move"
```

---

### Task 4: Load a truck from the contract's held lots

**Files:**
- Modify: `upande_coffee/api/contractapi.py`
- Modify: `upande_coffee/hooks.py` (Delivery Note `validate`: add `upande_coffee.api.contractapi.validate_contract_truck`)
- Test: `upande_coffee/tests/test_coffee_contracts.py`

**Interfaces:**
- Consumes: Tasks 2–3.
- Produces:
  - `load_truck(contract: str, lines: list[dict], permit: str, vehicle: str, driver: str, destination: str) -> str` (POST): `lines` items `{"so_detail": str, "bags": int, "pockets": float}`; kg = bags × bag_kg + pockets. Builds one draft Delivery Note from all contract orders named by the lines with `make_delivery_note(so, target_doc=dn, kwargs={"for_reserved_stock": 1})`, keeps only the chosen rows, sets each row's qty, `custom_no_of_bags`, `custom_no_of_pockets`, `custom_outturn_number` (= `lot_outturn`) and batch from `row_lot(so_detail)`, warehouse; sets `custom_dispatch_permit`, `vehicle_no`, `driver_name`, `custom_dispatch_destination`; stamps via `journeyapi._stamp`. Returns the DN name. Refuses (lot named) pockets ≥ bag_kg, kg ≤ 0, kg above the lot's `left_kg`, lines from another contract, or an existing draft truck for the same rows.
  - `validate_contract_truck(doc, method=None) -> None`: first line returns unless some row has `custom_outturn_number` (no DB reads for other notes). Then for rows whose `against_sales_order` is a contract order: the row's batch must equal `row_lot(so_detail)["batch"]` and its qty must not exceed `left_kg` (excluding this DN); throws naming the lot. Rows of non-contract orders: untouched.

- [ ] **Step 1: Write the failing tests**

```python
class TestTruck(IntegrationTestCase):
    def test_truck_from_two_rounds_carries_outturns(self):
        <round 1: lot b1 200 kg; round 2 (new SO, same contract): lot b2 100 kg>
        frappe.set_user(harvest_manager())
        dn = frappe.get_doc("Delivery Note", contractapi.load_truck("TEST-1",
            [{"so_detail": r1, "bags": 3, "pockets": 0}, {"so_detail": r2, "bags": 1, "pockets": 40}],
            "8196", "KDB 196Z", "Justus Mutai", "NKG Ruiru"))
        self.assertEqual(sorted((i.custom_outturn_number, i.batch_no, i.qty) for i in dn.items),
                         sorted([(o1, b1, 180), (o2, b2, 100)]))
        self.assertEqual((dn.custom_dispatch_permit, dn.vehicle_no, dn.custom_dispatch_destination), ("8196", "KDB 196Z", "NKG Ruiru"))
        dn.submit()
        st = contractapi.contract_status("TEST-1")
        self.assertEqual(sorted(l["left_kg"] for l in st["lots"]), [0, 20])

    def test_truck_over_held_refused(self):
        <lot b 100 kg held>
        with self.assertRaisesRegex(frappe.ValidationError, b):
            contractapi.load_truck("TEST-1", [{"so_detail": r, "bags": 2, "pockets": 0}], "1", "V", "D", "X")
        with self.assertRaisesRegex(frappe.ValidationError, "pocket"):
            contractapi.load_truck("TEST-1", [{"so_detail": r, "bags": 0, "pockets": 60}], "1", "V", "D", "X")

    def test_truck_in_contract_currency(self):
        <USD buyer contract, site default forced KES>
        dn = <load_truck>; self.assertEqual(dn.currency, "USD")

    def test_hand_edited_batch_refused(self):
        <dn from load_truck>; dn.items[0].batch_no = <other estate batch, same item>
        with self.assertRaisesRegex(frappe.ValidationError, <lot>):
            dn.save()

    def test_weighbridge_and_report_see_truck(self):
        <submitted truck dn>; <push "Clean coffee out" ticket for its customer, net = dn kg, alloc handler Coffee Dispatch, submit>
        self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "weighbridge_ticket"), <ticket>)
        rows = coffee_dispatch_summary.execute({"from_date": today(), "to_date": today()})[1]
        self.assertTrue(any(r["delivery_note"] == dn.name and r["source"] == "Endebess" for r in rows))
```

- [ ] **Step 2: Run to verify they fail**

Run: `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_coffee_contracts`
Expected: FAIL (`load_truck` missing).

- [ ] **Step 3: Implement `load_truck`, `validate_contract_truck`, the hook entry**

Check after mapping whether the reserved batch arrived on the row (ERPNext attaches it only when `use_serial_batch_fields` is off); set `batch_no` from `row_lot` with `use_serial_batch_fields = 1` if it did not. Add a test `test_roses_note_skips_contract_check`: a Delivery Note with no `custom_outturn_number` rows saves with `frappe.db.sql` call count unchanged by the hook (patch `contractapi.row_lot` to raise; the save must still pass).

- [ ] **Step 4: Run tests to verify they pass**

Run: same. Expected: PASS. Also run `bench --site webstore.localhost run-tests --module upande_coffee.weighbridge.test_weighbridge_allocation` — expected: only the 2 pre-existing failures.

- [ ] **Step 5: Commit**

```bash
git add upande_coffee/api/contractapi.py upande_coffee/hooks.py upande_coffee/tests/test_coffee_contracts.py
git commit -m "Estate sales: load a truck from a contract's held lots"
```

---

### Task 5: "Coffee Dispatch Note" print format

**Files:**
- Create: `upande_coffee/upande_coffee/print_format/coffee_dispatch_note/coffee_dispatch_note.json` (doc_type Delivery Note, module Upande Coffee, standard Yes, print_format_type Jinja, custom_format 1) and `coffee_dispatch_note.html`
- Test: `upande_coffee/tests/test_coffee_contracts.py`

**Interfaces:**
- Consumes: a submitted truck (Task 4) or outgrower dispatch note.
- Produces: print format named exactly `Coffee Dispatch Note`.

Layout (from the March notes): title "COFFEE DISPATCH NOTE"; note no. (DN name), dispatch date, movement permit, customer, destination, vehicle, driver; line table `# | Outturn Number | Grade | Bags | Pocket (kg) | Net Weight (kg)` (grade = outturn grade name, short code e.g. AB); totals row; weight summary (full bags × bag kg, pockets, grand total); "Prepared by" = owner; DISPATCH OFFICER and RECEIVER name / signature / date blocks; footer "This is an official dispatch document. All weights are in kilograms (kg)." All totals computed from the lines in the template, none typed. Pin table and logo widths with min/max (printview and wkhtmltopdf size differently).

- [ ] **Step 1: Write the failing test**

```python
def test_dispatch_note_prints_lines_and_totals(self):
    dn = <submitted truck: 3 bags + 0 of b1 (o1), 1 bag + 40 of b2 (o2)>
    html = frappe.get_print("Delivery Note", dn.name, print_format="Coffee Dispatch Note")
    for s in (o1, o2, "8196", "NKG Ruiru", "KDB 196Z", "280"):  # 180 + 100 kg grand total
        self.assertIn(s, html)
    self.assertNotIn("None", html)
```

- [ ] **Step 2: Run to verify it fails**

Run: `bench --site webstore.localhost run-tests --module upande_coffee.tests.test_coffee_contracts`
Expected: FAIL (print format not found).

- [ ] **Step 3: Create the print format files; migrate**

- [ ] **Step 4: Run the test; then open `/printview?doctype=Delivery Note&name=<dn>&format=Coffee Dispatch Note` and its PDF on webstore.localhost and compare both against `~/Downloads/DISPATCH KDB 196 Z.docx` (same fields, columns, signature blocks; totals match lines)**

Expected: PASS; both renderings fit one A4 width without overflow.

- [ ] **Step 5: Commit**

```bash
git add upande_coffee/upande_coffee/print_format/coffee_dispatch_note upande_coffee/tests/test_coffee_contracts.py
git commit -m "Estate sales: Coffee Dispatch Note print format"
```

---

### Task 6: "Estate Sales" dashboard view; retire whole-outturn allocation entry points

**Files:**
- Modify: `upande_coffee/www/coffee-dashboard.html`

**Interfaces:**
- Consumes: `contractapi.estate_lots`, `buyer_contracts`, `next_contract_ref`, `allocate`, `contract_status`, `release_lot`, `load_truck`; `outgrowerapi.list_buyers` for the buyer list.
- Produces: sidebar button `data-view="sales"` "Estate Sales", panel `<div class="view" id="v-sales">`, loader `loadSales` registered in `VIEW_LOADERS`.

Screens (existing dashboard styles: `.card`, `.tbl`, drawers via `openDrawer`, `api` / `post`, `toast`):
- **Contracts list**: contract, buyer, currency, held / dispatched / left kg, value; row opens the contract.
- **New allocation** (drawer): buyer; contract (buyer's open contracts from `buyer_contracts` or "New" prefilled with `next_contract_ref`); price per kg for each grade present among ticked lots; lots table from `estate_lots` (outturn, grade, in store, held for whom, free; tick + kg defaulting to free). Save → `allocate`, toast with the order name.
- **Contract detail**: lots table from `contract_status` (outturn, grade, rate, held, dispatched, released, left, "Release" button → `release_lot` with kg prompt defaulting to left), grade totals, buttons "Add lots" (allocation drawer with this buyer + contract fixed) and "Load a truck".
- **Load a truck** (drawer): lots with left kg > 0, bags + pockets inputs (live kg = bags × bag kg + pockets, red if over left), permit, vehicle, driver, destination (default last used for this contract). Save → `load_truck`, then open the DN form (`/app/delivery-note/<name>`) to check and submit; link to its "Coffee Dispatch Note" print.
- **Retire**: remove the "Estate Outturns · Allocate to Buyer" card and its loader (`loadAllocations`, `openAllocate`). Journey estate button "Delivery note to buyer" (`note-sale`) → becomes "Sell lots" and opens the New allocation drawer with that outturn's lots ticked. Server functions `outgrowerapi.allocate_outturn` / `journeyapi._sale_note` stay (unused) this release.

- [ ] **Step 1: Build the view, drawers and retirements**

- [ ] **Step 2: Syntax-check the page script**

Run: `python3 -c "import re;s=open('upande_coffee/www/coffee-dashboard.html').read();open('/tmp/claude-1000/s/754188489976/scratchpad/cd.js','w').write('\n'.join(re.findall(r'<script>(.*?)</script>',s,re.S)))" && node --check /tmp/claude-1000/s/754188489976/scratchpad/cd.js`
Expected: no output (exit 0).

- [ ] **Step 3: Walk it in a browser on webstore.localhost as a Coffee Harvest Manager user**: allocate two lots from two outturns to a USD buyer; add a lot in a second round; load a truck from both rounds; release the remainder of one lot. Check every figure against `contract_status`. Expected: no console errors; figures match.

- [ ] **Step 4: Commit**

```bash
git add upande_coffee/www/coffee-dashboard.html
git commit -m "Estate sales: dashboard view to allocate lots, load trucks, release; retire whole-outturn allocation"
```

---

### Task 7: Rolled-back end-to-end run and handover

**Files:**
- Create: `upande_coffee/dev/estate_sales_e2e.py` (script, not a unit test; same pattern as `backups/coffee-dispatch-2026-12-14/dispatch_e2e.py`: one transaction, rolled back, `LIVE_KES=1` forces the site default currency to KES, runs as a Coffee Harvest Manager user, uses the real weighbridge scale prefix and whole-kg weights)

- [ ] **Step 1: Write the script**: contract for a USD buyer over lots from two estate outturns → second round → truck from both rounds with permit / vehicle / driver / destination → submit → weighbridge ticket "Clean coffee out" allocated as Coffee Dispatch → release the rest of one lot → contract done → Sales Invoice from the DN keeps outturn numbers → report and dashboard Dispatch tab list the truck → print format renders. Print PASS/FAIL per check and a total.

- [ ] **Step 2: Run it**

Run: `cd ~/frappe-v16-bench/sites && LIVE_KES=1 ../env/bin/python ../apps/upande_coffee/upande_coffee/dev/estate_sales_e2e.py`
Expected: every check PASS, "test documents left: none".

- [ ] **Step 3: Run the whole new test module and the weighbridge tests once more**

Expected: `test_coffee_contracts` all pass; weighbridge only the 2 pre-existing failures.

- [ ] **Step 4: Commit and push**

```bash
git add upande_coffee/dev/estate_sales_e2e.py
git commit -m "Estate sales: rolled-back end-to-end script"
git push origin HEAD:upande_coffee
```

Deploy note for the handover (not done by this plan): deploy needs `bench migrate` (new fields, print format, Stock Settings, permissions).
