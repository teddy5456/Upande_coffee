# Coffee Nursery — how it works and how to demo it

This guide explains the Coffee Nursery module from end to end: what each screen is for, where every number comes from, and a click-by-click demo script. For a short technical summary see `nursery.md`.

---

## 1. The idea in one paragraph

The nursery has room for **300,000 seedlings**. Seed arrives in **consignments** from a supplier such as the Coffee Research Institute, sometimes late. Each consignment is sown onto a **bed** as a **lot**: one variety, on one bed, from one consignment. A lot then moves through fixed **steps**: seed preparation, bedding, germination, potting, maintenance, hardening and ready. Staff check every bed **daily** for pests and disease, water and weeds. Sick plants go to the **sick bed** and suspicious ones to **quarantine**. Every month the nursery **reviews** labour, fertiliser and how far the plants have grown. Finished seedlings are shared between **CSR**, **infilling** of the estate's own blocks, and **external sale**. Each share has a target percentage of capacity. People **reserve** (pre-order) seedlings, and **dispatches** send them out. Everything the nursery buys is kept in a simple **purchase log**.

```
 Seed Consignment ──► Nursery Lot (bed × variety) ──► Seedling Dispatch ──► CSR / block / buyer
   (arrival, delay)      │  steps: plan vs done              ▲
                         │  counts: alive, sick, lost        │
        Daily Check ─────┤  (pests, water, weeds, losses)    │
     Monthly Review ─────┘  (labour, fertiliser, growth)     │
                                              Seedling Reservation (pre-order, target %)
 Nursery Purchase (simple spend log)      Coffee Nursery Settings (capacity, targets, timings)
```

---

## 2. Where to find it

| Place | What you see |
|---|---|
| Desk tile **Coffee Production** | Animated tile: a coffee tree grows, sets green cherries that ripen red, and turns into the Upande arrow. Opens the Coffee Production workspace |
| Workspace **Coffee Production** (`/app/coffee-production`) | The parent area. Four cards: **Coffee Nursery** (live, with plants in the nursery, healthy, ready, capacity bar and any warnings) and three marked *Coming soon*: **Crop Nutrition Planning**, **Scouting** and **Production**. Click the nursery card to go in |
| Workspace **Coffee Nursery** (`/app/coffee-nursery`) | Live strip (plants in the nursery, healthy, ready, sick/quarantine), alert pills (daily check overdue, lots behind plan, overdue reservations, late seed), and tiles grouped by job. Each tile shows a record count and has a **+** button to create a new record |
| Nursery sidebar | Home · Coffee Production (back up) · Nursery Dashboard · Every day · Beds & seed · Allocation · Reviews & spend · Setup |
| Dashboard `/coffee-nursery` | Upande-themed page with 7 tabs (section 5) |

Who can use it: **System Manager** and **Coffee Harvest Manager** have full access. **Coffee Harvest User** can create, edit and submit, but cannot delete or cancel.

---

## 3. The records, one by one

### 3.1 Coffee Nursery Settings (set once)
| Field | Meaning | Default |
|---|---|---|
| Capacity | Seedlings the nursery can hold | 300,000 |
| CSR % / Infilling % / External sale % | Share of capacity for each use. **Must add up to 100** | 10 / 40 / 50 |
| External sale price | Default price per seedling on sale reservations | — |
| Process timing (days) | Arrival → preparation 2, → bedding 3, → germination 45, → potting 20, → hardening 150, → ready 30 | Change to the nursery manager's real figures |
| Water per 1,000 seedlings per day | Used to work out each bed's water need on the daily check | 60 L |
| Sick bed alert % | A lot is flagged on the bed map when this share of its plants is sick or in quarantine | 5 % |

### 3.2 Nursery Bed
A physical bed. **Bed type** is one of Seed Bed, Potting Bed, Hardening, Sick Bed or Quarantine. It also holds the nursery section (shade house), size (area is worked out), capacity, and an Active tick. Sick Bed and Quarantine beds hold plants from every lot.

### 3.3 Seed Consignment (procurement)
One order of seed for one variety.
- **Expected arrival** vs **arrived on** gives **days late**. While the seed is still awaited, it counts up against today. Record the **reason** for the delay.
- **kg × seeds per kg** (default 3,500) gives **estimated seeds**.
- **Seeds bedded** is the total of the lots sown from this consignment. **Seeds remaining** = estimated − bedded.
- Also holds the germination test %, cost, and a link to the purchase log entry.
- Status moves from Ordered to Arrived automatically once an arrival date is entered.

### 3.4 Nursery Lot — the heart of the module
One variety, on one bed, from one consignment.

**What staff type in** (only these three counts):
- **Seeds bedded**
- **Germinated** (counted at germination)
- **Potted** (counted at potting)

**Step plan.** Every lot gets these 8 steps automatically: Seed Arrival → Seed Preparation → Seed Bedding → Germination → Potting → Maintenance → Hardening → Ready.
- **Planned date** = the lot's planned seed arrival (the consignment's *expected* date) plus the timings in Settings.
- **Done on** = filled in when the step happens. The **"⟨step⟩ done today"** button does this in one click.
- **Days late** = done date − planned date. For the next open step it is today − planned, if that is in the past.
- **Stage** = the last step that is done. A lot that is ticked **Closed** shows as Closed.
- Because plans start from the *expected* seed arrival, **a late consignment shows as days late on every later step**. That is how procurement delays show up in the process.

**Worked-out counts** (read only):

| Figure | How it is worked out |
|---|---|
| In sick bed | moved to sick bed − recovered − died in sick bed |
| In quarantine | moved to quarantine − released − died in quarantine |
| Losses | every Loss row (died or culled after germination) |
| Dispatched | total on submitted Seedling Dispatches from this lot |
| Healthy | (potted, else germinated, else bedded) − losses − dispatched − sick − quarantine |
| Germination rate | germinated ÷ bedded |
| **Success rate** | (plants still alive + dispatched) ÷ bedded |
| **Failure rate** | (never germinated or not potted + losses) ÷ bedded |

Success + failure = 100 %.

**Movements table.** Each row is To Sick Bed, Sick Bed Recovered, To Quarantine, Quarantine Released, or Loss (with where the plant died). Daily checks add these rows for you. You can also add them by hand, for example when sick plants recover.

**Where the plants stand.** The lot starts on its seed bed. Once it is potted, it stands on the **"Potted seedlings stand in"** bed (potting or hardening). The bed map uses this.

**Safety checks.** The lot refuses to save if:
- germinated > bedded, or potted > germinated;
- moves, losses and dispatches add up to more plants than the lot holds;
- the consignment is a different variety.

### 3.5 Nursery Daily Check (submit)
One per day (or one per section). Press **Load beds** to get one row per open lot on each active bed, plus the sick bed and quarantine. Each row's **water needed** is already filled in (healthy plants ÷ 1,000 × the litre rate).

For each row, record:
- **Pests & diseases**: tick pest and/or disease, say what it was, its severity (Low/Medium/High), plants affected, and the action taken.
- **Water**: water applied (L) and soil moisture.
- **Weeds**: level (None/Light/Moderate/Heavy) and whether the bed was weeded today.
- **Plants moved or lost**: number to the sick bed, to quarantine, and died or culled.

**When you submit**, the losses and moves are written onto each lot as movement rows. **Cancelling** the check takes them off again. A row with losses must name its lot. The totals at the bottom feed the dashboard.

### 3.6 Nursery Monthly Review (submit, one per month)
- **Labour**: activity (bed preparation, potting, weeding, watering, spraying…), workers, man-days and rate. Cost = man-days × rate.
- **Fertiliser, manure & chemicals applied**: product, type, bed/lot, quantity, unit and cost.
- **Stage of development**: press **Load lots** to get every open lot with its stage and healthy count, then add **height (cm)** and **leaf pairs**. The dashboard tracks these month by month.

### 3.7 Nursery Purchase (simple log)
Date, supplier, invoice number, and item lines. Each line has a category (Seeds, Fertiliser, Manure, Clear Polythene, River Sand, Forest Soil, Potting Tubes, Shade Nets, Grafting Materials, Wheelbarrow, Spades, Tools, Chemicals, Other), item, quantity, unit and rate. Amount and total are worked out. The log is **kept outside ERPNext stock**: it records spend and posts nothing to accounts.

### 3.8 Seedling Reservation (pre-order)
- **Purpose**: CSR, Infilling (pick the block) or External Sale (customer, price per seedling, deposit, balance due).
- **Variety** is optional; blank means any variety. Also holds the quantity and the wanted-by date.
- **Status** is worked out (Reserved → Partly Dispatched → Fulfilled). Set it to **Cancelled** to release the seedlings.
- **Over the allocation target**: if all live reservations for this purpose add up to more than its share of capacity, you get an orange warning and the box is ticked. Saving is still allowed, because management may agree to go over.

### 3.9 Seedling Dispatch (submit)
Seedlings going out. Pick the purpose, optionally a reservation (the recipient and block are filled in), then the lots and quantities. The lot picker only lists lots with healthy plants, Ready ones first.

It refuses to save if:
- a lot does not have enough healthy plants;
- the reservation is for a different purpose;
- a lot is the wrong variety for the reservation.

Sending more than the reservation still needs gives a warning only. Submitting updates the lots and the reservation; cancelling puts everything back.

---

## 4. The yearly flow on one page

1. **Settings**: confirm capacity, the % split and the timings.
2. **Order seed** and record a **Seed Consignment** with its expected date. Log the payment as a **Nursery Purchase**.
3. **Seed arrives**: enter *Arrived on* and the reason if it is late.
4. **Prepare beds and seed**: create a **Nursery Lot** for each bed × variety from the consignment, then press *Seed Preparation done today*.
5. **Bed the seed**: enter seeds bedded and press *Seed Bedding done today*.
6. **Every day**: do a **Daily Check** (Load beds → fill in → Submit).
7. **Germination**: enter the germinated count and mark the step done. Do the same at **potting** with the potted count, and set *Potted seedlings stand in*.
8. **Every month**: submit a **Monthly Review** (labour, inputs, Load lots → heights and leaf pairs).
9. **Customers and the estate pre-order**: create **Seedling Reservations**.
10. **Hardening → Ready**: mark the steps done, then record a **Seedling Dispatch** against each reservation.
11. When a lot is empty, tick **Closed**.

---

## 5. Reading the dashboard (`/coffee-nursery`)

The variety filter and date range sit at the top. The date range applies to daily checks, purchases and dispatches; stock figures are always as of today.

| Tab | What it answers | How to read it |
|---|---|---|
| **Overview** | How full and how healthy is the nursery? | In the nursery vs capacity (with a bar), healthy, ready & hardening, sick bed/quarantine, success %, failure %, dispatched, lots behind plan. Charts: *Plants by stage* and *Allocation*. Table: success/failure by variety. *Due in the next 45 days* lists reservations as **covered** or **short** |
| **Beds** | What is physically where? | One card per bed, grouped by section. Plants vs capacity (the bar turns red above 100 %), and each lot with its stage. An orange *sick* badge appears when a lot passes the sick-bed alert % |
| **Lots & timeline** | Which lots are late and how well each is doing | Click a lot to see its 8 steps: green = on time, amber = late, red = overdue and not done. Success and failure charts by variety. **Where the days are lost**: only the days each step *added* to the delay. *Seed Arrival* there means procurement |
| **Daily checks** | Are checks happening, and what are they finding? | Last check date (red if stale), days with pests/disease, water applied as % of need, losses. Separate charts for water needed, water applied, beds with pests or disease, beds needing weeding, and plants lost. A pest & disease log sits underneath |
| **Monthly review** | What does the nursery cost in labour and inputs, and are the plants growing? | Man-days, labour cost and fertiliser cost per month. Labour by activity and inputs applied for the latest month. Stage of development as lot × month (height, leaf pairs, stage) |
| **Seed & purchases** | Is procurement on time, and where does the money go? | Consignments with expected vs arrived, a days-late pill and the reason. Spend per month, spend by category, and the purchase list |
| **Reservations** | Can we meet what we promised? | Reserved vs target for CSR, infilling and external sale. The targets bar shows green = dispatched, tan = reserved, grey = still free, red outline = over target. Open reservations are matched against stock that is ready or hardening **in wanted-by order**, so two pre-orders never count the same seedlings |

The **Record** links in the left rail open a new daily check, lot, reservation, dispatch, purchase or monthly review.

---

## 6. Demo script (about 15 minutes)

Before you start, reload the demo data: `bench --site webstore.localhost execute upande_coffee.dev.nursery_demo.run`, then open http://localhost:8012 as Administrator / admin.

The demo data contains:
- 20 beds;
- 7 consignments: two arrived about three weeks late with reasons, and one Ruiru 11 order is still awaited for 10 Dec;
- 9 lots across 5 varieties at every stage from germination to ready;
- 60 days of daily checks, 6 monthly reviews and 29 purchases;
- 11 reservations and 4 dispatches.

1. **Desk → Coffee Production tile.** Point out the animation (tree → ripe cherries → Upande arrow). The Coffee Production page shows where the nursery sits: one live area and three coming next (crop nutrition, scouting, field production). Click **Coffee Nursery**. In the nursery workspace, show the live strip and the alert pills, such as "N lots behind plan".
2. **Dashboard → Overview.** "We hold about 198k of 300k. 82k are ready or hardening. Overall success is about 77 %." Then the allocation bars: CSR, infilling and sale against their targets.
3. **Lots & timeline.** Click a Ruiru 11 lot. "Seed was due 1 March and came on the 24th: 23 days late. Every later step inherits that." Then show *Where the days are lost*, where procurement is the biggest bar.
4. **Seed & purchases.** The consignments table shows the delay reasons, then the spend per month and by category.
5. **Beds.** The bed map: hardening yard, potting shades, sick bed and quarantine.
6. **Daily checks.** Water needed vs applied, the pest & disease log. **Live:** click *+ Daily check* → **Load beds** → on one row, tick Disease, type "Leaf rust", set 20 to the sick bed and 3 died → **Submit**. Open that lot: the sick bed count rose by 20, losses by 3, and healthy fell by 23. Optionally cancel the check to show the figures go back.
7. **Monthly review.** Labour by activity, inputs, and the height / leaf pairs table.
8. **Reservations.** "Block 11 replant wants 30,000 SL28 by March. We have none ready, so it shows **short**. That's the signal to sow more SL28."
9. **Live dispatch.** Open a reservation such as *Chepchoina outgrowers* → **Create → Dispatch seedlings** → pick a Ready Batian lot → enter a quantity → Submit. The reservation becomes Partly Dispatched or Fulfilled, and the lot's healthy count drops.
10. **Guard rails** (optional): try to dispatch more than a lot holds and it is blocked. Reserve 50,000 for CSR and you get the over-target warning.

---

## 7. Before going live

- [ ] Clear the demo data: `bench --site <site> execute upande_coffee.dev.nursery_demo.clear`. It only runs on bench sites.
- [ ] Settings: replace the default timings, water rate and % split with the nursery manager's real figures.
- [ ] Create the real beds and the coffee varieties (Coffee Variety Protocol).
- [ ] Decide who records daily checks and give them **Coffee Harvest User**.
- [ ] Decide whether the purchase log stays as a simple log or should post to ERPNext stock and accounts later.

## 8. Known limits

- Purchases do not touch ERPNext stock or the ledger, as chosen.
- Grafting is not tracked as its own step. It can be logged as a labour activity, and grafting materials are a purchase category.
- Monthly growth (height, leaf pairs) is typed per lot, not per plant sample.
- Dispatch does not raise a Sales Invoice for external sales. Price, deposit and balance are recorded on the reservation only.
