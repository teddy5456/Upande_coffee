# Weighbridge: bin movements, pickup link and supervisor check — design

Date: 2026-12-09. Builds on `2026-12-02-weighbridge-design.md`,
`2026-12-02-weighing-settings-design.md` and `2026-12-08-post-harvest-in-upande-coffee-design.md`.
Spans three code bases: the PC app (ghost-mann/upande-weights-scales), upande_sensors
(upandeltd/Upande-Sensors, crop-agnostic) and upande_coffee (this repo, coffee rules).

## Why

The coffee supervisor wants to check that what leaves the parchment store (bins) is what
reaches the dry mill, and to see bin stock move with every weighed load. Today the
weighbridge PC knows nothing about bins or Harvest Pickups: the office matches every
ticket to a pickup / drying assignment / bin afterwards, by hand, and the operator never
sees which pickup or bin a load belongs to. Field staff also type pickup weights by hand
(Pickup Weights page) — every live pickup (1,103) carries a typed weight, avg 15.6 kg/debe.

The weighbridge is the only scale. Every trip crosses it twice (loaded and empty); the
PC already shows net = |first − second| live, so "operators shouldn't calculate" needs
no new maths — only rollout (real trips on Upande Weights & Scales, not V3) and a
clearer net display.

## Goals

1. **Operator names the movement and the bin at the weighbridge.** For bin scenarios
   (Tables → bins, Bins → dry mill, Bin → bin) the PC shows the bins with type and stock,
   the operator picks the bin, and after the second weight the screen shows
   `BIN 3 (P1): 4,200 → 5,150 kg`.
2. **Cherry trips link to their Harvest Pickup at weigh time.** The pickup names its
   tractor; when that tractor crosses, the PC proposes its open pickup (one tap to
   confirm, pick from list when none/several). After the empty weight it shows
   `Net 1,710 kg · 114 debes · 15.0 kg/debe`.
3. **The ERP allocates automatically (approach A).** A ticket that arrives carrying its
   links is allocated by the existing handlers with no office click. Only tickets that
   break a rule go to the office as "To check".
4. **Supervisor movements report** in the Coffee workspace: per bin per day
   opening + in (tables → bins, bin → bin in) − out (bins → dry mill, bin → bin out) =
   closing; dry-mill received vs bins → dry mill tickets; differences highlighted.
   Plus a weekly **kg per debe per block** view.

## Non-goals

- No new stock posting path for existing movements: stock moves through Teddy's
  documents (Harvest Pickup Receive, Drying Assignment, Coffee Intake). The one addition
  is Bin → bin, a plain Material Transfer.
- No change to pay, harvester payments or Coffee Payment.
- No store-side scale or store count; the weighbridge is the only figure.
- Dispatch keeps its current office allocation (needs a Delivery Note). Tables → bins
  keeps office allocation of the Drying Assignment (user: 25–30 DAs are open at once on
  live, so neither the system nor the operator should pick it at the bridge).

## Anti-goals (failure even if it "works")

- A second stock record for the same coffee (PC or ticket posting its own Stock Entry).
- Field staff on the Kahawa Trail app blocked from creating pickups because the server
  suddenly demands a tractor.
- The operator screen getting slower or more cluttered for plain cherry trips.
- A per-block kg/debe shown for a single mixed-block trip as if it were that block's
  real figure.

## Decisions taken (user, 2026-12-09)

- Movements table audience: the **supervisor**, checking store → dry mill matches.
- The **operator picks the bin** at the weighbridge (option A of "who names the bin").
- Store records nothing; the weighbridge is the only scale.
- Trucks/tractors cross **twice** (loaded + empty) — no stored tare.
- Pickup ↔ ticket link **by tractor**: the pickup names its tractor in the field app.
- kg per debe **per block** is wanted, compared against weighbridge kg.
- Approach **A**: ERP auto-allocates tickets that carry their links.
- **Auto-submit too**: auto-allocation also submits the downstream document (Coffee
  Intake; Drying Assignment once all its types are removed) so ledger stock moves at
  weigh time. No separate "weighed vs posted" figure.
- **Estate bins → dry mill**: the week's internal Sales Order is auto-created on the
  first trip of the week (existing outturn numbering); later trips that week join it.
- **Outgrowers**: the office books the outgrower in first (their Sales Order / outturn,
  as today); the truck is then weighed loaded and empty; the system pieces the rest
  together from the booking.
- **Tables → bins**: operator picks the target bin; the office links the Drying
  Assignment afterwards (as today), with the bin and kg pre-filled.
- One trip from the tables goes to **one bin**.

## Approaches considered

- **A. ERP auto-allocates (chosen).** Ticket carries pickup / bin / scenario; the ERP
  builds and submits the Coffee Weighbridge Allocation with the existing handler rules.
  Fast and no office matching; an operator mistake goes straight in and is corrected by
  cancel + redo of the allocation.
- **B. ERP pre-fills a draft, office submits.** A human check before stock moves, but bin
  stock and the movements view lag by however long the office takes — undoes most of the
  gain of the operator picking the bin.
- **C. PC posts stock itself.** Rejected: bypasses Drying Assignment / Coffee Intake /
  Harvest Pickup and creates two stock records for the same coffee.

## Design

### Live facts the design rests on

- Harvest Pickup: `tractor` Link → Asset (asset_name = number plate, inconsistent
  spacing: " KTCB 998H", "KAB625U", "KTCB 490 L"); only 138 / 1,103 live pickups name a
  tractor. Child Harvest Pickup Detail = block (Warehouse), bucket_count, weight_kg.
- Ticket `vehicle` is free text, upper-cased; matching must ignore spaces
  (`_norm_vehicle` already exists in sensors).
- Bins: Coffee Settings → `post_harvest_bins` (warehouse, parchment_type, capacity,
  active); one parchment type per bin; `post_harvest/bins.py` has `held_kg`,
  `held_by_type`, `check_targets`.
- Existing handlers (`weighbridge/handlers.py`): CherryIntake (pickups → Weighed;
  stock on Receive), DryingRemoval (adds type_removals with target bin to a draft
  Drying Assignment; stock on DA submit), InternalIntake (creates a **draft** Coffee
  Intake with source bin; stock on its submit; needs a Sales Order / outturn).

### Boundary: sensors stays crop-agnostic

upande_sensors must not learn about pickups or bins. Two generic hooks, both registered
by upande_coffee:

- `weighbridge_pull_extras(bridge)` → dict merged into the PC pull under `extras`
  (coffee returns `open_pickups` and `bins`). Pulled on the normal pull plus a light
  "extras only" pull every 2 minutes so a new pickup appears quickly.
- `weighbridge_ticket_links` — the PC sends a structured `links` object on the ticket
  (e.g. `{"harvest_pickups": [...], "bin": "BIN 3 - KL", "to_bin": ...}`); sensors stores
  it on a new JSON field `links` on Weighbridge Ticket (not in `extra`, which is
  truncated to 10 × 140 chars and printed), and after insert calls
  `weighbridge_auto_allocate(ticket)` for the load type's handler, enqueued after commit.

### PC app

- New per-load-type setting (in Sensor Settings load types, so it travels in the pull):
  `link_kind` = none | pickup | bin | bin_pair. Coffee's ensure_load_types sets it:
  Cherry → pickup; Tables → bins → bin (target); Bins → dry mill → bin (source);
  Bin → bin → bin_pair (new load type, new handler, see below).
- **Pickup**: on the first (loaded) weight for a pickup load type, match the typed
  vehicle against `open_pickups[].tractor_plate` (normalised). One match → banner
  "HP-…-0006 · 114 debes · Blocks 4, 7 — Confirm"; several/none → picker listing open
  pickups (date, tractor, blocks, debes, field clerk). The operator may choose more than
  one pickup (existing rule allows several per truck). After the second weight:
  `Net · debes · kg/debe`.
- **Bin**: picker of active bins showing type, stock kg, capacity, fill bar; bins of the
  wrong type for the scenario are shown but disabled with the reason. After the second
  weight: `BIN n (type): before → after kg`; warn (not block) if over capacity — the ERP
  rule is the gate.
- Net display: larger net with "loaded X − empty Y" underneath.
- Offline: uses the last pulled extras, shows "bins/pickups as of HH:MM"; the ticket
  still saves with its links and allocates when it syncs. The PC adjusts its own cached
  bin stock for tickets it saved since the last pull so consecutive trips show sane
  before/after figures.

### ERP auto-allocation (upande_coffee)

`auto_allocate(ticket)` builds a Coffee Weighbridge Allocation from `ticket.links`,
runs the handler's normal validate, and submits it as the allocator (ignore
permissions, flag `auto_allocated=1` on the allocation). Any validation error: roll
back, leave the ticket `To Allocate`, write the message to `allocation_flag` prefixed
"To check:", so it appears in the office list with the reason. Per scenario:

- **Cherry**: rows from the linked pickups' block rows, kg split by debe share
  (existing `propose_cherry_split`). Pickups → Weighed. Receive stays a human step.
- **Tables → bins**: NOT auto-allocated. The ticket goes to the office's To Allocate
  list with the bin pre-filled on the allocation row (kg = net); the office picks the
  Drying Assignment and the table coffee type. On allocation submit, if every coffee
  type loaded on the DA now has a removal row, the DA is submitted automatically.
  Until the office allocates, the PC shows the bin with the load as "awaiting office"
  (local cached adjustment) and the report lists it under "not yet allocated".
- **Bins → dry mill**: Coffee Intake (internal) with source = chosen bin, parchment
  type = bin's type, kg = net, on **this week's internal Sales Order**, auto-created on
  the first trip of the week via `post_harvest/outturn.py` numbering (weekly lot) for
  the internal customer; then the intake is **submitted**.
- **Outgrower**: the office books the outgrower in first (Sales Order with outturn, as
  today). The pull sends booked outgrower SOs with no intake yet (customer, outturn,
  date). On the PC the operator picks the booking (filtered by the party they choose;
  auto-picked when that outgrower has one open booking). ERP creates the outgrower
  Coffee Intake on that SO with kg = net and bags from the ticket, and submits it.
  No booking found → "To check".
- **Bin → bin**: new handler `Coffee Bin Transfer` → Stock Entry Material Transfer
  between bins (same item, kg = net), submitted. Follows bin type/capacity rules from
  `bins.py`.
- **Cherry**: pickups move to Weighed (as today). Receive stays the Coffee Receiver's
  step — it is a physical check at the wet mill, not a document chore. (My call.)

### Bin stock

Auto-allocation submits the downstream document, so ledger stock (Bin) is the bin
figure. The only lag is Tables → bins waiting for the office; the PC shows those loads
as "awaiting office" on the bin and the report lists them separately.

### Supervisor report: "Bin Movements"

Script Report in upande_coffee, Coffee workspace tile. Filters: date range, bin,
scale. Sections:

1. Per bin per day: opening, in by scenario, out by scenario, closing (ledger), plus
   tickets still awaiting office allocation.
2. Bins → dry mill trips: ticket, time, bin, net kg, Coffee Intake, its status
   (none / draft / posted), posted kg. The dry mill has no scale of its own, so there is
   no independent "received" figure: the check is "every weighed trip reached a posted
   intake at the same kg" plus section 3. Rows with no intake, a draft older than a day,
   or posted kg ≠ ticket kg are highlighted. (Builder-check finding; my call.)
3. Unweighed movements: stock moves out of a bin (Stock Ledger) with no ticket behind
   them — coffee that left without crossing the bridge.

A second view, **kg per debe per block (weekly)**: kg = sum of block-row weight_kg from
ticketed pickups, debes = bucket_count; shows trip count and single-block trip count,
and the single-block-only kg/debe beside the all-trips figure.

### Pickups without a tractor

- Our Expo coffee app: tractor becomes required on the Pickup screen.
- Server: not required (Kahawa Trail would break). Pickups with no tractor are still in
  the PC list for manual pick. The report shows the % of pickups with a tractor so the
  supervisor can push it up. Making it required server-side is a later decision once
  Kahawa Trail sends it.

### Rollout

Depends on upande_coffee `post-harvest` (merged into `upande_coffee`, not deployed) and
upande_sensors main being deployed + migrated on kaitet-group, and a PC release via
PC App Updates. Live today has only crop Cherry and one load type, no release uploaded.
Test on webstore.localhost (bench has live post-harvest data) with the simulator scale
KWB, as the real users (operator device user, Coffee Receiver, supervisor).

## Calls made after the builder check (mine, correctable)

- **Who auto-allocation runs as:** the enqueued job switches to Administrator for the
  allocation (the device user gets no coffee roles); the allocation records
  `auto_allocated=1` and the ticket's operator, so the audit trail shows who weighed it.
- **Direction:** Bin → bin is Incoming like every other coffee load type (loaded first).
  The pickup banner fires when the vehicle is entered, whichever weight comes first.
- **Scope:** live has one weighbridge (ECE, Endebess) and one global bin table, so no
  per-scale/farm filtering of bins or pickups in this round.
- **Pickup window:** same as today — pickups dated the weighing day or the day before.

## Left to the builder

Exact field names, report layout details, the PC picker styling (follow the existing
app.css), polling mechanics for the 2-minute extras pull, test structure.

## Risks to watch

- Auto-submit removes the human check on Coffee Intake; a wrong bin or wrong booking
  is fixed by cancelling the allocation (which must cancel the submitted intake first —
  the cancel path changes from "delete draft" to "cancel submitted").
- The live Server Script "Drying Assignment - fix Completed capacity recheck" sets
  ignore_validate on DA saves and must be disabled at deploy (see post-harvest doc).
