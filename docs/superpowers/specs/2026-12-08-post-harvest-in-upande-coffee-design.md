# Post Harvest inside upande_coffee

2026-12-08 · branch `post-harvest` (from `weighbridge`) · PR to
teddy5456/Upande_coffee `upande_coffee`

## Why

Kaitet runs this module (`upande_coffee`) on live. They want the post-harvest
flow fixed **in this module**, not in a separate app. On 2026-12-08 a separate
app (`upande_coffee_postharvest`, ghost-mann) was built on the bench to work the
flow out end to end. This change brings what that app learned into the live
module's own documents, so users and live data carry on.

Trigger: estate Coffee Intake fails with "Insufficient Stock … Coffee
Parchment-P1 … BIN 4", because drying books every bin as generic
COFFEE-PARCHMENT.

Success: on the bench, the whole chain from a received pickup to clean coffee
by grade runs with stock right at every stage, by parchment type. After that,
the PR can be reviewed and deployed with a clear go-live list.

## The flow (as the user described it)

1. Harvest Log: debes per harvester, paid per debe.
2. Tractor to the weighbridge; cherry tracked block-wise; stock in.
3. Cherry goes to the wet mill (P1/P2/P3/P-Lite), straight to the tables
   (aerobic) or to anaerobic containers. All of it ends on the drying tables,
   tracked by harvest day, with moisture readings.
4. Off the tables on a separate scale (not the weighbridge), then into bins.
5. Every bin holds one grade. Bins can be added or removed. Filling depends on
   what is free.
6. Bin to the weighbridge again. The weight can come out higher or lower than
   the books say. Bags are taken off.
7. Booking the dry mill gives the outturn number, for Endebess or for an
   outgrower: `WW` + `EM` + `NNNN`. WW is the **season week of the harvest**,
   and NNNN **runs through the season** (user, 2026-12-08).
8. Several weighbridge trips per booking. Gross is the weighbridge weight
   including bags.
9. After milling, the output is recorded by grade.

## Approaches

- **A. Keep this module's documents, add what is missing (chosen by the
  user).** Drying Assignment, Coffee Intake, Sales Order outturn and Outturn
  Statement stay the screens people use. Live data needs no migration.
- B. Move the separate app's doctypes in and retire these. This would be
  cleaner, but it needs a data migration and retraining. Rejected.
- C. Keep the separate app beside this module. Rejected: the user's
  colleagues want one module.

## What is already done on this branch (before this change)

- **`stock-rework` (32c6f45, 2026-12-01):**
  - Parchment is tracked by type, from the tables to the mill.
  - Parchment Type has an item.
  - Cherry leaves the wet mill when it goes on the tables.
  - Drying start weights are filled in.
  - Outturns use their own order's types.
  - The Coffee Stock Stages report.
  - The `stock_reset` go-live script.
  - `dev/e2e_stock_flow.py`.
- **`weighbridge` (2026-12-02/03):** Coffee Weighbridge Allocation with
  handlers for cherry → pickup, drying removal, estate/outgrower intake and
  dispatch. Also the /coffee-weighbridge page, and weighing settings on
  upande_sensors' Sensor Settings.
- The nursery commits on this branch move out again to
  `upande_coffee_production` (d5bd5a1). Their net effect on the code is nil.

## What this change adds (step → document)

| Step | Document (live module) | Change |
|---|---|---|
| 2 | Harvest Pickup | none (weighbridge allocation already books the ticket kg) |
| 3 | **Drying Assignment** rows | add `route` (Wet Mill / Aerobic / Anaerobic). Anaerobic rows take cherry from an anaerobic container. |
| 3 | Anaerobic loads | when a container is emptied onto the tables it gets **its own** Drying Assignment (route Anaerobic, linked container, stated cherry kg), whose load entry takes cherry from the container warehouse, not the wet mill. |
| 3 | **Anaerobic Container** (new, small) | each container is a warehouse. A Material Transfer moves the day's cherry batch from the wet mill into it ("Fill container" button on the container). |
| 3 | **Moisture Reading** (new) | drying table, assignment, %, time. The table shows the latest reading, and a reading is required before an assignment can be submitted off the tables (warning only, see "Left to the builder"). |
| 4 | Drying Assignment submit | unchanged stock (dry kg by type into the bin). Add `scale` and a moisture % on each removal row. |
| 5 | **Coffee Settings → Bins** (new child table) | warehouse, parchment type, capacity, active. Validation: a removal or full-batch row may only go to a bin of its type, and not over capacity. A "suggest bins" helper (by type, most room first) is used by the form and the phone. Changing a bin's type is refused while it holds stock of another type. |
| 6, 8 | **Coffee Intake** rows | add bags, gross kg, tare (bags × a **new** Coffee Settings `bag_tare_kg`, default 0.6 kg; `bag_weight_kg` stays the 60 kg clean bag), net, `empty_bin`, book kg, gain/loss. Estate: the stock moves the weighed net out of the bin (capped at the bin). "Bin now empty" books the remainder as gain or loss to the stock adjustment account. Several intakes per Sales Order = several trips. The SO shows trips, net and gain/loss. |
| 7 | **Sales Order** outturn number (`selling_hooks._assign_outturn_number`) | WW comes from a new `custom_harvest_date` on the SO. Estate: defaults to the oldest harvest day off the tables, of the ordered types, that no estate SO has had yet. Outgrower: required, and not after the order date. NNNN = max of this season's numbers + 1, never reset weekly (Coffee Settings `outturn_lot_resets`: Every season (default) / Every week). Numbers already on SOs are kept. |
| 9 | Outturn Statement | unchanged rules. Shows outturn % = output ÷ net received. |
| — | **Post Harvest** workspace, sidebar, navigation block and `/post-harvest` page | ported from the separate app, reading these documents. The page has the views Overview, Harvest days, Tables, Bins, Dry mill, Kilos through. |
| — | `dev/e2e_post_harvest.py` | the whole chain with asserts, rolled back (extends `e2e_stock_flow`). |

**The phone (upande-coffee-mobile, Post Harvest tab)** is re-pointed to
`upande_coffee.api.post_harvest.*`, with the same screens mapped to these
documents. An OTA update follows.

## Constraints

- Credit ghost-mann for every commit, with no Claude lines. The PR goes to Teddy's repo
  (`teddy5456/Upande_coffee`, base `upande_coffee`) as a **draft**. The user
  keeps adding commits while testing on the bench. Nothing is deployed.
- Bench only: webstore.localhost (:8012). Live is read-only (REST) for checks.
- Don't break live data: new fields only, defaults that leave old documents
  valid, and no renames of existing fields or doctypes.
- About 50 live Server Scripts override or extend this module. The PR can't
  change them. The go-live doc lists the ones that touch this flow and what to
  do with each.
- Escape `_` in SQL LIKE (except where it is meant as a one-character
  wildcard, commented).

## The "what was broken" report

This goes in the PR description and in `docs/post-harvest.md`, re-checked
against live (read-only) when the PR is opened. For each item: the symptom,
the cause, and which commit fixes it (stock-rework, weighbridge or this
change) or why it is a go-live step (stock reset, Server Scripts,
permissions).

## Non-goals

- Payments (Coffee Payment, per-debe pay) and Harvest Log are not touched.
- No data migration of old Drying Assignments, Intakes or Outturns. The
  stock reset at go-live sets the opening count.
- The separate app `upande_coffee_postharvest` is not deployed. It stays as a
  reference and is retired once this PR is merged.

## Routes and types (user, 2026-12-08)

| Route | Types allowed on the table row |
|---|---|
| Wet Mill | P1, P2, P3, PL (P-Lite), Mbuni |
| Aerobic | Naturals |
| Anaerobic | **Anaerobic**: a new Parchment Type with its own item `Coffee Parchment-Anaerobic`, created by `setup_parchment_types` on migrate. It has its own bins and its own outturns. |

Aerobic cherry still comes out of the wet mill warehouse, because the weighbridge books all cherry there.
Anaerobic cherry comes from the container. The row's type is checked against
its route.

## Weighbridge trips with several bins

The truck's ticket net (truck tare off) is coffee **with bags**. On the
Bins → dry mill allocation, each row (bin, type) gets **bags** and its kg is
the row's **gross with bags**. The rows must add up to the ticket net
(the existing tolerance applies). The allocation creates the Coffee Intake with
gross, bags, tare and net per row. A trip typed straight on a Coffee Intake
(no ticket) works the same way.

If the weighed net of a row is more than the bin holds and "Bin now empty" is
not ticked, the excess is still booked as a gain, and the form warns. The bin
held it, and dropping kilos would put stock wrong at the dry mill.

## Left to the builder

- **Moisture before taking coffee off the tables:** warn, don't block. The
  target moisture % goes in Coffee Settings (my call: 11–12 % target, warning
  only).
- **Store step (4):** coffee goes straight from the tables to the bins, as
  this module does today. A "store" warehouse between the two isn't added
  unless the user asks for it (my call).
- Where the Bins table lives: Coffee Settings, so ops manage it in one place
  (my call).
