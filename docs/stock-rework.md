# Coffee stock rework (Dec 2026)

Coffee stock now follows the factory's monthly stocks sheet ("Coffee Summary
2026/27"): parchment is kept **by type** (P1, P2, P3, PL, Mbuni, Naturals)
from the drying tables to the mill, so every figure can be counted.

## The flow and what each step does to stock

| Step | Document | Stock |
|---|---|---|
| Cherry received | Harvest Pickup (Received) | + cherry, Wet Mill, batch `CHERRY-<date>` (unchanged) |
| Debes put on the tables | Drying Assignment, **saved** (In Progress) | − the batch's cherry, + wet parchment by type in **Coffee Drying Tables** (debes × kg per debe). Editing the rows re-posts it. |
| Dry parchment off the tables | Drying Assignment, **submitted** | − this assignment's wet parchment from the tables, + the weighed dry kg **by type** into each bin. The difference is the drying loss. |
| Estate coffee to the mill | Coffee Intake (internal customer) | bin → Dry Mill, same type item |
| Outgrower coffee arrives | Coffee Intake (external customer) | + Dry Mill, the grower's types |
| Milling | Outturn Statement | − the types **its own order** brought in (from its submitted intakes), + clean grades in the Clean store |

Parchment Type now holds its stock Item (`Coffee Parchment-<type>`), the
coffee type the tables use for it (`P-Lite` → PL), kg per debe and the clean
factor. `after_migrate` fills blanks from the sheet; ops can change them.

## Fixes this includes

- Drying repack wrote everything as one generic `COFFEE-PARCHMENT`; bins could
  never be counted by type.
- Outturns always consumed the generic item (Parchment Type had no item), so
  an outgrower's outturn ate estate parchment; grade items are not batched, so
  the batch_no on the output failed the submit (no outturn had ever been
  submitted on live).
- Cherry stayed in the wet mill until drying finished, and the repack took a
  share of the whole day's batch rather than what was dried.
- Drying initial weight was never filled → yield/loss meaningless.
- Dashboard stock ignored the per-type items; now also shows stock by stage.
- "Coffee Stock Stages" report rebuilt in the sheet's layout.

## Going live (kaitet-group)

1. Deploy + `bench migrate` (adds the fields, links Parchment Types to their
   items, creates `Coffee Drying Tables - KL` with the wet mill's Farm).
2. Pick a count date. Get the month tab of the stocks sheet filled for that
   date (tables debes, bins by type, issue to mill, mill stocks).
3. Dry run, read every line:
   ```
   bench --site <site> execute upande_coffee.stock_reset.run \
     --kwargs "{'path': '/path/stocks.xlsx', 'sheet': 'DEC', 'posting_date': '2026-12-31'}"
   ```
   It also prints the sheet's tables debes next to the open Drying
   Assignments: close or fix assignments until they agree, because every open
   assignment will later take its own debes off the tables.
4. Re-run with `'apply': 1`. One Stock Reconciliation sets every coffee item in
   every warehouse to the count (old `COFFEE-PARCHMENT`, stale cherry batches
   and the Jan–Mar dry-mill stock go to zero; outgrowers' unmilled parchment at
   the dry mill is kept as their intakes say) and marks open Drying
   Assignments as already on the tables.
5. Nothing may be posted with a date **before** the count afterwards: a
   reconciliation sets an absolute balance, so a backdated entry is silently
   absorbed. Keep backdating limits tight.

Assumptions read from the sheet (check them with the factory):
- Bin columns are running intake; the "Issue to Mill" figure is taken out of
  the P1 bins, starting with the bin whose count matches it (DEC: BIN 4
  32,380 of 32,390 — it holds only Naturals afterwards). Override with
  `'issue_from': '[4, 1]'`.
- Everything issued was milled (dry mill = 0); "Mill stocks" are the clean
  grades in the Clean store; "Others" is booked as grade UG.
- The wet mill column is empty: no cherry is held overnight.

## Testing on a dev site

`bench --site <site> execute upande_coffee.dev.e2e_stock_flow.run` runs the
whole chain (pickup → tables → bins → intakes → outturns → cancel) with
assertions and rolls back. Live Server Scripts that override app methods
(receive_pickup, payments, …) are not part of this change.
