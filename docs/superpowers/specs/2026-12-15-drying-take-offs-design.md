# Drying take-offs: stock moves when a table comes off

Date: 2026-12-15. Status: agreed with the user in conversation; builder check done; awaiting doc approval.

## Why

A Drying Assignment (DA) puts one batch on several drying tables. Stock moves from the tables store to the bins only when the whole DA is submitted. But tables in the same batch dry at different speeds: P1 and P3 dry quickly, while P2 and Naturals take longer. So DAs sit in draft, the bins in the system stay short of what is on the floor, and nobody can see what has really come off.

Live on 2026-12-15 (read-only survey) had 22 draft DAs:

- **7 marked "Completed" but unable to submit.** In every case P2 was loaded but never recorded as taken off, and in DA-2026-12-00004 P1 too. The removals typed in (P1/P3 to BIN 2, P-Lite to BIN 3) moved no stock.
- **Completed drafts also free their tables in the system.** `_refresh_drying_table` and `table_contents` skip `drying_status = 'Completed'`, so table 198 (P2, DA-2026-12-00005) shows as Available while coffee is still on it.
- **8 Naturals DAs In Progress since 1 Dec.** Two of them hold about 3,600 and 3,200 kg wet.
- **8 empty ones from September and October** (no wet kg, no load stock entry).
- **No removal came through the weighbridge.** The dashboard's "move one table to the bins early" button, which already posts stock immediately, has never been used, because the team records by coffee type across several tables, not table by table.

The user's own words: "most are in draft hence stock can't move and they don't dry at the same time", and "even if drying assignments remain in draft there's no indicator to show live movement". They also said: "I don't want you to over-engineer the design for something that will fail. I need a robust system."

## Goals

1. Every take-off moves its stock at once: the wet kg leaves the tables store and the dry kg enters the bin. A draft DA never holds stock back.
2. There is one way to record a take-off (a trip). The Drying tab board and a weighbridge trip both call the same code.
3. The DA closes (submits) itself when its last table is off.
4. A tables board on the Coffee Dashboard Drying tab shows what is on every table and for how many days, and what came off today.
5. A one-off clean-up of the 22 live drafts, so the system matches the floor.

## Non-goals

- No "ready to come off" prediction. The board does not depend on moisture readings: live has none recorded yet. Existing moisture fields and readings stay as they are.
- No per-table dry weights. A trip's dry kg is for the trip, not for each table.
- No change to how tables are loaded (DA rows, capacity check, the load stock entry).
- No change to how the factory weighs or to the PC weighbridge app.

## Anti-goals (this would be a failure even if it ran)

- Any route where coffee comes off but no stock moves (today's Completed-but-draft state).
- Several ways to record the same thing that can disagree with each other.
- A board that shows guesses instead of what the system holds.

## Approaches considered

- **A. Every take-off moves stock immediately; the batch closes when its last table is off.** CHOSEN by the user. It matches how coffee actually dries, keeps one document per batch so drying loss still traces to the batch, and builds on the live `move_table_to_bin` code.
- B. One DA per table. Simple engine, but 7–30 DAs per day's batch (Naturals use 20–30 tables), batch totals pieced together, and it changes how loading is done.
- C. Submit the batch with leftovers carried into a new DA. Quick to build, but documents multiply and drying loss splits across DAs that don't match reality.

## The design

### Take-off (a trip)

The user confirmed that coffee comes off in **several trips that don't line up with tables**: one truck can carry half a table, or parts of several. So the unit is a **trip**, not a table.

**A trip** = some dry kg of one coffee type, from one DA, into one bin, on one day, with an optional moisture % and, if it came by weighbridge, the ticket. It also ticks **which of that type's tables are now empty** (none, some or all).

On save, the trip posts **one Repack Stock Entry at once**:
- **Into the bin:** the trip's dry kg. The bins are right the moment the truck tips.
- **Out of the tables store:**
  - If the trip empties the **last** of that type's tables on this DA, everything still on the tables for that type goes out. So the whole drying loss for that type lands on the closing trip, and totals come out exact.
  - Otherwise, wet kg equal to the trip's dry kg goes out, capped at what is still on the tables for that type.
  - Until the closing trip, the tables store shows a little more wet coffee than is really there. That is accepted: it is simple, never negative, and exact once the type is off. *(My call.)*

**Recording:**
- Each trip is a row in the DA's existing `early_removals` child table. Store the trip's dry kg, bin, moisture, date, stock entry, the wet kg it took out, and the comma-separated tables it emptied. Add the fields `weighbridge_ticket` and `emptied_tables`. The row's `drying_table` holds the first emptied table, or is blank for a partial trip. *(Builder may restructure the child table; the facts to keep are these.)*
- The rows of emptied tables get `moved_to_bin = 1`, and those tables' occupancy is refreshed.
- A table with two types (e.g. 151: P-Lite and P3) is empty only when both types have been ticked empty.

**Refused:**
- a submitted DA;
- a type not loaded on this DA;
- a type whose tables are all already empty. The weighbridge allocation then says so and names the DA. *(My call: refuse rather than post a plain stock move, so coffee can't enter the bins without leaving a table.)*
- ticking a table that isn't on this DA with this type, or is already empty;
- a bin failing the existing `bins.check_targets`;
- two trips saved at the same moment on one DA: lock the DA row, so they go one after the other.

**Warned, not refused:** a type's total dry kg over its total wet kg (it has happened on live: P-Lite 158 kg wet came out at 180 kg dry).

**Undo** a trip: cancel its stock entry, delete its row, and put back the tables it emptied. Only while the DA is a draft. If a later trip of the same type exists, undo the later one first, so the wet amounts stay consistent.

### Two doors, one function

1. **Drying tab board:** tap a table to open the trip form for its DA and type. The form lists that type's tables still on, unticked: tick the ones this trip emptied. Enter the dry kg, the bin and an optional moisture %, then save.
2. **Weighbridge allocation, handler "Drying Removal":**
   - Today it appends `type_removals` rows (no stock moves) and submits the DA when "Last load" is ticked. It becomes a take-off.
   - The allocation names the DA and, per row, the coffee type, kg and bin, plus a multi-select "Tables now empty" (it may be left blank).
   - Cancelling the allocation undoes its take-off.
   - The "Last load" tick goes away: ticking the last tables empty closes the type, and the DA closes itself (see below).

Both doors call the same server function (e.g. `drying_assignment.take_off(assignment, coffee_type, dry_kg, target_bin, emptied_tables, moisture_pct=None, posting_date=None, weighbridge_ticket=None)`; the exact name and signature are the builder's).

### The batch closes itself

After each trip, if no table/type on the DA is still on, the DA sets its end_date to the last take-off date and submits itself.
- Submit must post nothing new: every kg already moved.
- `on_submit_create_repack` already returns without posting when every table went early. That path becomes the only path for DAs that have take-offs.
- Cancelling a submitted DA still reverses everything: every take-off's stock entry, then the load entry (`on_cancel_reverse_repack` already does this).

### What goes away

- The removal-mode choice and its three tables on the DA form for new work (Full Batch, Per Table, Per Coffee Type: `full_batch_*`, `table_removals`, `type_removals`). They are hidden, not deleted: submitted DAs keep their history.
- The "Drying Completed" tick and `drying_status = Completed` as a human step. The status becomes derived: In Progress while anything is on, Completed when the DA submits.
- Occupancy and `table_contents` stop treating "Completed" as "off". A table is off only when a take-off moved it.

### Tables board (Drying tab)

Uses only what the system holds (mockup: `.superpowers/brainstorm/…/tables-board-v2.html`, not committed).

- **Top line:**
  - kg wet on the tables now;
  - the number of tables with coffee;
  - dry kg into the bins today;
  - the number of tables over the age limit.
- **One tile per drying table:**
  - number, type(s), days since loaded, wet kg;
  - colour:
    - blue: drying;
    - amber: coming off (a trip has taken some of this type, the table isn't ticked empty yet);
    - red: days on table > **Coffee Settings "Flag tables after (days)"**, a new Int field, default 21;
    - green: came off today (with its bin);
    - grey: empty.
- Tap a tile to see its DA, debes, wet kg and load date, and take it off (or undo today's take-off).
- Data comes from the DA rows that are still on (not from `Drying Table.status`), so the board can never disagree with the stock.
- The existing Drying tab KPIs and tables list are replaced by the board. The existing moisture-readings and assignments lists stay below it.

### One-off clean-up of live drafts (run once at deploy, after a dry run)

On live there are no Per Table or Full Batch removals and no early removals. All 7 stuck drafts use Per Coffee Type, so only `type_removals` need converting (checked 2026-12-15; the script re-checks and stops if that changes).

1. **Dry run first.** It lists every DA, what it would post (date, kg, bin) and what would fail, and posts nothing. The user sees the list before the real run.
2. **Empty drafts** (no load stock entry, no wet kg, started before 2026-12-01) are deleted. They hold no stock.
3. **Drafts with hand-typed `type_removals`** (the 7 "Completed"):
   - Each removal row becomes a trip dated the DA's `end_date`, or, if blank, the day it was set Completed (`modified`). Each trip ticks **all** that type's tables as empty, because the team recorded that type as off.
   - Types never removed (the P2 cases) stay on their tables and show on the board.
   - `drying_status` goes back to In Progress. A DA with everything off submits itself, as it would normally.
   - Saves skip the table capacity re-check (`flags`), since this coffee was already placed.
4. **A DA whose trip can't post** (backdating limit, a bin check, stock at that date) is skipped, left exactly as it was, and listed with the reason. The run never force-posts and never stops halfway through a DA. The user decides what to do with what is listed. *(My call.)*
5. **In-Progress drafts** are left alone and simply show on the board.

## Constraints

- upande_coffee only.
- Live branch `upande_coffee` (teddy5456/Upande_coffee). Commits credited to ghost-mann, with no Claude co-author line.
- The shared checkout is on `coffee-calendar-outgrowers`: build in a git worktree, never switch the checkout's branch.
- Sales Order, Delivery Note and roles are untouched.
- The stock entries follow the existing pattern: `_new_entry`, `_parchment_row` (zero valuation, `apply_coffee_defaults`).
- Frappe v16; permissions as today (write on Drying Assignment to take off).
- Pushing does not deploy. The live clean-up runs only after the user says so.

## Left to the builder

- Function names and signatures, and where the take-off code lives (DA module vs `stockflowapi`).
- How the board form handles a table with two types, and whether undo is offered after today.
- The posting time of a take-off entry (today's early move uses 14:00).
- Whether the hidden removal-mode fields are hidden by property setter or in the doctype JSON.
- The child-table layout for trips (reuse `early_removals` or a new child table), as long as each trip keeps the facts listed above.
