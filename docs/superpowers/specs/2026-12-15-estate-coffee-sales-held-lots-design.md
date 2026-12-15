# Estate coffee sales: buyer contracts with held lots

Date: 2026-12-15 · Site: Kaitet live (kaitet-group.upande.com), app `upande_coffee`

## Why

Endebess sells its own clean coffee straight to buyers (e.g. Bernhard Rothfos Intercafe, delivered to
NKG Ruiru). The deal is struck before any truck is loaded: the buyer takes a set of lots, at a price
agreed per grade, and those lots are then theirs. Trucks are loaded from them over one or more days.
Buyers need every line of a dispatch note to name its **outturn number** and grade.

Today live can only allocate a **whole outturn** to one buyer and make one note per outturn
(`outgrowerapi.allocate_outturn` → `journeyapi._sale_note`). Real trucks mix many outturns: the
March 2026 notes (KDB 196 Z, KCW 102 W, KCD 894 N) carry 5–19 lines from up to 14 outturns each, with
movement permit, vehicle, driver and destination, and were typed up by hand (header totals don't
match line totals).

Outgrower coffee keeps its own path (Dispatch to Grower, per outturn) and is out of scope here.

## Terms

- **Lot**: one outturn × one grade of clean coffee. On live it is a Batch named `{outturn}-{grade item}`
  (grade items are batched, stock UOM Kilogram), sitting in the estate clean store
  (`Coffee Settings.milled_store_warehouse`, "Coffee Clean Warehouse - KL").
- **Contract**: the buyer's Sales Order made by allocation.
- **Truck**: one Delivery Note against the contract.

## Goals

1. Allocate: choose a buyer, set a price per grade, tick lots from the estate clean store (any number
   of outturns, part of a lot allowed). This makes the buyer's Sales Order, one row per lot, and
   **holds those exact batches** for it.
2. A held lot cannot be sold, dispatched or moved by anything else.
3. Load a truck from the contract: pick only from its held lots (bags / pockets per line), add movement
   permit, vehicle, driver, destination → Delivery Note.
4. A printed dispatch note in the March layout, with totals computed from the lines, and signature blocks.
5. The contract shows per lot: held, dispatched, still held; and per grade: price, kg, value.
6. The weighbridge checks each truck against its Delivery Note exactly as today (Coffee Dispatch handler).
7. Invoice per truck from its Delivery Note (standard ERPNext).

## Non-goals

- Outgrower dispatch (unchanged; it already works per outturn).
- Collins's request to split shared parchment bins into virtual bins (separate job, parchment stage).
- Auction / Nairobi Coffee Exchange sales, cupping-based pricing.
- Changing how outturns create lots.

## Anti-goals (a failure even if it "works")

- A lot sold or dispatched twice, or a truck carrying a lot not held for that buyer.
- A note whose header total disagrees with its lines (the hand-typed March problem).
- Holding stock for other businesses' orders as a side effect of switching reservation on.
- Losing the outturn number on any line, note, invoice or report.

## Approaches considered

- **A. Sales Order + ERPNext stock reservation of exact batches — chosen.** The contract is the SO;
  holding is ERPNext's Stock Reservation Entry (reservation by Serial and Batch, `sb_entries` per batch,
  `delivered_qty` tracked per batch); trucks are `make_delivery_note(..., for_reserved_stock=1)`.
  Delivered / billed tracking, invoicing and "can't use reserved stock elsewhere" come free.
  Cost: Stock Settings → enable stock reservation (company-wide switch; `auto_reserve_stock` stays 0,
  so only orders we reserve are affected).
- **B. Own "Coffee Allocation" doctype** linked to a plain SO, holds enforced in our code. Rejected:
  duplicates the SO and puts every hold / balance / edge case on us.
- **C. "Held for" field on each Batch** + separate priced SO. Rejected: nothing ties lots to the
  contract; balances and over-delivery checks are weak.

## Design (as decided)

### Allocation (contract)

- Screen on the coffee dashboard, replacing the card "Estate Outturns · Allocate to Buyer"
  (whole-outturn allocation becomes the case "tick every lot of one outturn").
- Inputs: buyer (customer), currency from the buyer's party account (USD buyers get USD), price per
  grade, lots ticked from a list of estate-store lots showing outturn, grade, kg in store, kg already
  held for someone (and whom), kg free.
- Creates and submits a Sales Order:
  - one row per lot: item = grade item, qty = kg held, uom Kilogram, rate = that grade's price,
    warehouse = estate clean store; the lot (batch) lives on the row's Stock Reservation Entry only.
  - business unit, farm, cost centre stamped as for other coffee notes (`journeyapi._stamp`).
  - reserves each row's batch via ERPNext stock reservation (Serial and Batch based).
- Only lots of **estate** outturns are offered (`ownership` says estate), from the estate store.
- Adding lots to an existing contract, and releasing held lots (unreserve, close the row), are
  allowed while not dispatched.

### Truck (Delivery Note)

- From the contract: "Load a truck" lists the contract's still-held lots; the user enters bags and
  pockets per line (kg = bags × `bag_weight_kg` + pockets, as `calculate_item_weights` does),
  movement permit, vehicle, driver, destination.
- Built with ERPNext's SO→DN mapping for reserved stock, so rows carry SO links, rates, batches and
  reservations are consumed. Rows keep `custom_outturn_number`, so `validate_outturn_limits`, the
  Coffee Dispatch Summary report and the dashboard Dispatch tab see them as today.
- A truck may not carry more of a lot than is still held for this contract.
- New Delivery Note fields: movement permit, destination. Vehicle and driver use the standard
  `vehicle_no` and `driver_name`.

### Printout

- Print format "Coffee Dispatch Note" on Delivery Note, matching the March notes: shipment / note no.,
  date, permit, customer, destination, vehicle, driver; lines # / outturn / grade / bags / pockets /
  net kg; totals and the 60 kg-bag summary computed from the lines; dispatch officer and receiver
  signature blocks. Works for outgrower dispatch notes too.
- Verify in browser print view and in the PDF (wkhtmltopdf sizes differ).

### Weighbridge, invoice, report

- Unchanged handler: ticket "Clean coffee out" → office allocation (Coffee Dispatch) against the
  truck's DN, customer must match, tolerance `dispatch_tolerance_pct`.
- Invoice: Sales Invoice from the DN (standard); rows keep outturn numbers.
- Contract view: per lot held / dispatched / left (from the SRE `delivered_qty`), per grade totals.

## Constraints and facts

- Live Global Defaults currency is KES; buyers may be USD — always take currency from the buyer's
  account / SO (the 12-14 Ingavi bug).
- Stock reservation is currently off on live (`enable_stock_reservation` 0, `auto_reserve_stock` 0,
  `auto_reserve_serial_and_batch` 1, `allow_partial_reservation` 1, negative stock off).
- Both live estate outturns (09EM0010, 10EM0001) have a batch for every grade; estate store kg equals
  estate outturns' owed kg (51,250 kg on 12-14).
- Live runs `upande_coffee` from teddy5456/Upande_coffee branch `upande_coffee`; deploys are separate
  from pushes.
- Test with the rolled-back end-to-end script pattern (`backups/coffee-dispatch-2026-12-14/dispatch_e2e.py`),
  as a real coffee user, with the site default currency forced to KES.

## Field placement (user, 2026-12-15): Sales Order is shared and sensitive

Live: 7,703 Roses Sales Orders vs 48 Endebess in 90 days; Sales Order Item carries 40 packhouse custom
fields and none from coffee. Therefore:

- **Sales Order Item: no new fields.** A row's lot is the batch on its Stock Reservation Entry
  (`sb_entries`); outturn = the batch name before the first `-` of the grade item
  (`{outturn}-{grade item}`); bags / pockets are computed from kg; released kg is read from the
  reservation entries (cancelled / reduced), not stored on the row.
- **Sales Order header: 2 fields only**, `custom_coffee_sale` (Check) and `custom_coffee_contract`
  (Data), inside the existing Coffee tab (`custom_endebess_tab`), gated like the other coffee fields
  (`depends_on` business unit contains "endebess") and listed in `sales_order.js` TAB_FIELDS.
- **Delivery Note header: 2 fields**, `custom_dispatch_permit`, `custom_dispatch_destination`, next to
  `weighbridge_ticket`, gated by the same endebess `depends_on`. Delivery Note Item: none new (it already
  has coffee's `custom_outturn_number`, `custom_no_of_bags`, `custom_no_of_pockets`).
- **Hooks that run for every order / note exit first**: the Sales Order guard sits inside
  `sync_endebess_service_items` after its non-Endebess exit; the Delivery Note check returns at once
  unless a row has `custom_outturn_number` (no DB reads for Roses / milk notes).
- **No permission change to any non-coffee role.**
- **Stock reservation UI hidden outside coffee**: with reservation enabled company-wide, ERPNext shows
  Stock Reservation → Reserve / Unreserve / Reserved Stock buttons on submitted Sales Orders and a
  "Reserve Stock" tick on the order and its rows. A separate client script (not `sales_order.js`,
  whose rule is "no-op on non-Endebess orders") removes the buttons and hides the ticks on every
  Sales Order except contract orders, where only "Reserved Stock" (view) stays; Reserve / Unreserve are
  hidden there too, because holds change only through the coffee screens.

## Decided by the user after the builder check (2026-12-15)

- **Price is per kg**, entered and stored as is (no conversion), per grade.
- **Adding lots later = a new Sales Order per allocation round**, grouped under one contract reference
  (same buyer). Existing orders and their holds are never edited. The contract view sums its rounds;
  a truck may load held lots from any round of the same contract (one DN from several SOs).
- **Coffee Harvest Manager** allocates and loads trucks. That role needs Sales Order create/submit and
  Stock Reservation Entry create/cancel (set by the app's permission setup, like
  `weighbridge.setup.ensure_permissions`). Test as a real Coffee Harvest Manager user.

## Calls made after the builder check (proposals, correctable)

- **Contract reference**: a field on Sales Order (e.g. `custom_coffee_contract`), offered from the
  buyer's earlier contracts or new (e.g. `{buyer short}-{season}-{n}`); no separate doctype.

- **Release**: per lot, at any time, for whatever is still held on that lot (e.g. a few kg left after the
  last full bags). Releasing unreserves that kg and short-closes the row (ERPNext will not reduce a row
  below delivered). A contract is done when every row is delivered or released.
- **Note number** = the Delivery Note name. **Movement permit** is typed per truck (March notes:
  8196 / 8197 / 8198, one per truck), free text on the DN, no kg-limited permit record.
- **Business unit**: contract orders carry "Endebess Coffee" for reporting, plus a contract flag
  (e.g. `custom_coffee_sale` on Sales Order). `selling_hooks.sync_endebess_service_items` and every
  booking / intake list (bookingapi, post_harvest, weighbridge party lists) must skip flagged orders,
  so a contract never takes an outturn number or charge rows, nor shows up as a parchment booking.

## Facts the builder check found in the code

- Sales Order Item has no coffee fields and gets none (see Field placement): the truck step fills the
  Delivery Note rows' `custom_outturn_number`, bags, pockets and batch from the row's reservation.
- ERPNext's SO→DN mapping only attaches the reserved batch bundle when `use_serial_batch_fields` is off;
  otherwise `calculate_item_weights` fills the batch from `{outturn}-{grade}`. Either is fine, test it.
- ERPNext blocks other use of reserved batches (`validate_reserved_batches`, `validate_reserved_batch_nos`).
  Side effect: the app's own moves out of the estate clean store (outturn cancel, `stock_reset`) fail
  while a lot is held: their messages must say which contract holds it.
- ERPNext "Update Items" on a submitted SO cancels and re-creates all reservations without batches
  (`update_child_qty_rate`): never use it on contract orders; hide it there.

## Left to the builder

- Exact screen layout of the allocation and truck screens within the dashboard's existing style.
- Naming of the new DN fields.
- How the old whole-outturn path (`allocate_outturn`, journey "Delivery note to buyer") is retired or
  routed into the new contract screen, without breaking estate outturns already allocated.
