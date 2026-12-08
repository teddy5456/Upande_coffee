# Post Harvest: the flow, what was broken, going live

Branch `post-harvest`, December 2026. This branch makes the post-harvest
chain work in this module, from received cherry to clean coffee by grade.
Users keep the documents they already know: Drying Assignment, Coffee Intake,
Sales Order (outturn number) and Outturn Statement. No live data is migrated.
The stock reset at go-live sets the opening count.

Design: `docs/superpowers/specs/2026-12-08-post-harvest-in-upande-coffee-design.md`.
Stock basics: `docs/stock-rework.md`.
Weighbridge: `docs/weighbridge.md`.

## The flow

| # | Step | Document | Stock |
|---|---|---|---|
| 1 | Harvest Log | Harvest Log | none (per-debe pay) |
| 2 | Weighbridge, block by block | Harvest Pickup → Receive (or a weighbridge allocation) | + cherry, Wet Mill, batch `CHERRY-<date>` |
| 3a | Anaerobic: fill a container | **Anaerobic Container** → "Fill from wet mill" | batch moves Wet Mill → the container's own warehouse |
| 3b | Onto the drying tables | **Drying Assignment** saved; each row has a **route**: Wet Mill (P1/P2/P3/PL/Mbuni), Aerobic (Naturals), Anaerobic (Anaerobic, its own assignment, from one container) | − cherry from the wet mill or the container, + wet parchment by type on the tables |
| 3c | Moisture | **Moisture Reading** per table (the table shows the latest) | none |
| 4–5 | Off the tables into bins | Drying Assignment submitted: dry kg by type, the **scale**, moisture %, a target bin per row | − tables, + each bin by type. A bin may only take its own type and only up to its capacity (**Coffee Settings → Bins**) |
| 6–8 | Book the dry mill | Sales Order with **Harvest Date** → outturn number `WW EM NNNN` | none |
| 6–8 | Each weighbridge trip | **Coffee Intake** rows with bags, gross, tare (bags × `bag_tare_kg`), net, "bin now empty" | estate: weighed net bin → dry mill; the difference against the books is a gain or loss entry at the dry mill. Outgrower: + dry mill |
| 9 | Milling | Outturn Statement, grades out; **outturn %** = output ÷ net received | − the order's own types, + clean grades |

**Outturn number.** WW is the season week of the coffee's harvest date. For
estate orders it defaults to the oldest harvest day off the tables that no
estate order has used yet; for outgrowers it must be entered. EM is the mill
code. NNNN counts up through the whole season (Coffee Settings
`outturn_lot_resets`: Every season by default, or Every week). Numbers already
on Sales Orders are kept. The form shows a preview of the next number.

**Where to look.**
- Teddy's own Coffee screens and forms: Drying Assignment, Coffee Intake,
  Sales Order (outturn number), Coffee Stock Stages. There is no separate
  post-harvest page.
- The **Coffee** workspace: Moisture Readings and Anaerobic Containers under
  Drying & Quality, and a Weighbridge section.
- The phone's Post Harvest tab.

## What was broken (live, read on 2026-12-08)

| Symptom on live | Cause | Fixed by |
|---|---|---|
| Estate Coffee Intake fails: "Insufficient Stock … Coffee Parchment-P1 … BIN 4" | Drying booked every bin as generic `COFFEE-PARCHMENT`. The bins hold ~147 t, all generic (BIN1 29,200; BIN2 6,960; BIN3 9,066; BIN4 39,248; BIN5 34,920; BIN6 27,460 kg), and no P1 at all | stock-rework 32c6f45 (parchment by type), plus the stock reset |
| Bins can't be counted by grade; a bin can hold anything | No bin ↔ type rule existed | this branch: Coffee Settings → Bins, one type per bin, capacity checked |
| All 7 Parchment Types have no item | Parchment Type had no item link | stock-rework (item per type, filled on migrate) |
| Outturns never submit: 4 submitted, 7 drafts, and the submitted ones ate generic stock | Outturn consumed the generic item, and grade items are not batched (batch_no failed) | stock-rework |
| Dry mill shows 235,015 kg generic parchment next to 13,820 P1, 1,190 Mbuni, 140 PL | Same generic item, plus Jan–Mar stock never milled out | stock reset |
| 20 Drying Assignments stuck In Progress; 5 marked Completed but never submitted | Submit failed on the generic stock and repack. A live Server Script also skips validation (see below) | stock-rework + Server Script review |
| Cherry stays in the wet mill until drying ends; a second assignment on the same day finds nothing | Repack took the whole batch at the end | stock-rework (cherry leaves when it goes on the tables) |
| Yield / drying loss meaningless | Initial weight never filled | stock-rework |
| No pickup received since 1 Oct (0 of 304 with received kg) | Coffee Receiver has no submit on Harvest Pickup; live uses Server-Script receive stand-ins | go-live permission step |
| No route (wet mill / aerobic / anaerobic), no containers, no moisture, no gain/loss, no bag tare | Never modelled | this branch |
| Outturn week = week of the order, lot number reset weekly | `_assign_outturn_number` used the order date | this branch (harvest-date week, season counter) |
| Anaerobic had no type of its own | — | this branch: Parchment Type "Anaerobic" with item `Coffee Parchment-Anaerobic` |
| Every desk page showed "No permission for Coffee Settings" to users without coffee roles | `coffee_selling.js` (loaded on every page) read Coffee Settings at start-up | this branch |

## Live Server Scripts that touch this flow

290 Server Scripts are enabled on live; 45 match coffee, harvest, drying,
outturn or the stock entries these make. The PR can't change them. Review each one at deploy:

| Script | Type / event | Action at go-live |
|---|---|---|
| **Drying Assignment - fix Completed capacity recheck** | DA Before Validate | **DISABLE.** It sets `doc.flags.ignore_validate = True` on every Completed assignment. Frappe then skips `validate` *and* `before_submit`, so the route/type check, the bin type and capacity check, and the moisture warning never run. The totals it recomputes are computed by the controller already. |
| TEMP Coffee stock entry - cost centre and adjustment account | Stock Entry Before Validate | Fill Coffee Settings → Coffee Stock Entries (cost centre, stock adjustment account), then **DISABLE**, as the script's own header says. Its proration only matches the old remark "Auto-created from Drying Assignment", so it no longer fires on the new entries. |
| TEMP Sales Order - coffee charges in order currency | SO Before Save | Disable once this module's `_resolve_endebess_rate` is deployed (its header says so). Check one KES order after. |
| TEMP Outturn - milling charges Delivery Note | API | Disable once `outturn_statement.create_delivery_note` is deployed; check one outgrower DN. |
| Outturn Statement - auto-calc Output Weight | OS Before Validate | Same rule as the module (bags × bag kg + pockets). Harmless; disable to keep one source. |
| Milling loss | OS Before Save | Recomputes `milling_loss` like the controller. Harmless; disable. |
| Coffee Receive Pickup, Receive Pickup (blind count), Coffee Receivable Pickups, Coffee Recent Received Pickups | API | Stand-ins for `receive_pickup`. Keep them until the phone and desk use the deployed method, then disable. |
| TEMP Harvest Pickup claims its buckets / delete gives buckets back | HP Before Insert / Delete | Not post-harvest. Keep. |
| Immediate Repost Patch | SE After Save (Submitted) | Not coffee-specific. Keep, but note that it deletes GL of an edited submitted entry. |
| PF Live Actuals on Harvest Submit/Cancel, Material Transfer Transit Notification, Quarantine Rejects Autopopulate, Sweet Sarah to Sweet Sara | Stock Entry | Not coffee. Keep. Watch that the anaerobic Material Transfers don't trigger the transit email. |
| Coffee Payment … / TEMP Coffee Backdated Payment … / TEMP Coffee pay posting / Coffee Ops … / Planner Grid … / Harvester ID collision | various | Pay and harvest side. Out of scope. Keep. |

## Going live (kaitet-group). Nothing is deployed by this PR

1. **Deploy upande_sensors main first.** The weighbridge settings live on
   Sensor Settings (see `docs/weighbridge.md`).
2. Deploy this branch, then run `bench migrate`. This adds the fields and
   doctypes, Parchment Type "Anaerobic" with its item, the "Anaerobic
   Containers" warehouse group, and the new tiles on the Coffee workspace.
   The Bins table starts empty, because every live bin holds only generic
   parchment. While it is empty, no bin rule is enforced.
3. Disable **Drying Assignment - fix Completed capacity recheck**. Fill Coffee
   Settings → Coffee Stock Entries, then disable the TEMP stock entry script.
   Work through the rest of the Server Scripts table above.
4. **Stock reset** at the count date, as in `docs/stock-rework.md` (dry run,
   then `apply`). Close or fix the 20 open and 5 "Completed" assignments
   first, so that the open assignments agree with the tables' debes. Until the
   reset, estate trips out of a bin are refused while the bin still holds
   parchment with no grade (generic `COFFEE-PARCHMENT`).
5. Then fill **Coffee Settings → Post Harvest**: `bag_tare_kg` (0.6),
   `target_moisture_pct` (12), and in **Bins** each bin's type and capacity
   (the factory decides). Do it **after** the reset: the bin rules count
   what a bin holds, so with ~147 t of generic parchment still in them every
   removal would be refused. The first migrate after the reset seeds the Bins
   table once from what each bin holds.
6. Give **Coffee Receiver** submit on Harvest Pickup (the Receive transition
   submits it). Then retire the receive stand-in scripts.
   Decide who does the factory steps. Live permissions today:
   - only Coffee Harvest Manager (and System Manager) can **submit** a Drying
     Assignment, i.e. take coffee off the tables;
   - only Stock User (and System Manager) can create a **Coffee Intake**, i.e.
     record a weighbridge trip;
   - Coffee Clerk and Coffee Receiver have no access to either.

   Grant the roles the factory staff hold (a Custom DocPerm on live). The phone
   app's Post Harvest tab needs the same.
7. Check one of each document on live: a pickup received, one assignment per
   route, a moisture reading, an assignment off the tables into a typed bin, an
   estate order with two trips (one marked "bin now empty"), an outgrower
   order, and an outturn statement.

## Testing on the bench

```
bench --site webstore.localhost execute upande_coffee.dev.e2e_post_harvest.run    # whole chain, rolled back
bench --site webstore.localhost execute upande_coffee.dev.e2e_stock_flow.run
python3 apps/upande_coffee/upande_coffee/tests/test_harvest_week.py
```
