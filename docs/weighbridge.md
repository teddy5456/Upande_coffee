# Coffee Weighbridge: go-live

Every load that moves coffee crosses the weighbridge. The **Upande Weights & Scales** app on the
weighbridge PC weighs it, even with no network, and syncs each ticket to the ERP. In the ERP each
ticket is **allocated** to the next coffee stage:

| Load type (seeded) | Next step on allocation |
|---|---|
| Cherry → wet mill / Cherry → drying tables | Harvest Pickup weights filled from the ticket, pickup moves to *Weighed*. **Receive** then books the ticket kg (no bucket scaling). |
| Tables → storage bins | Drying Assignment removal rows (coffee type, kg, bin). Submitting the DA still posts the repack. |
| Bins → dry mill | Draft internal Coffee Intake (parchment item, kg, source bin) for the chosen Sales Order |
| Outgrower parchment in | Draft Coffee Intake for the outgrower's Sales Order |
| Clean coffee out | Links the Delivery Note; the bridge checks the bag-based DN kg (reason needed over the tolerance) |

Allocation never posts stock itself; the coffee documents do, as before.

## Setup in the ERP (once)
Everything about weighing is set up in one place: **Sensor Settings → Weights & Scales**.
The PC app pulls it and cannot change it while it is connected to the ERP.

1. Deploy `upande_sensors` (branch `main`) and `upande_coffee` (branch `post-harvest`), then `bench migrate`.
   upande_coffee lists upande_sensors in `required_apps`. Migrate seeds the **Coffee** crop, its six load types and
   its field labels.
2. Create the device user, e.g. `weighbridge-kaitet@…`, with only the role **Weighbridge Device**, and
   generate its API key and secret.
3. In **Weights & Scales → Scales**, add a row:
   - Prefix `KWB`; Crops `Coffee`; the device user.
   - COM port and baud (COM1, 9600), and the ticket header.
   - **Allocate From** = the go-live date. Tickets before it are recorded but not queued.
   - Leave **Allow Simulator Tickets** off on live.
4. Check the rest of the tab:
   - **Crops** (load units).
   - **Load Types** (rename or add as needed; *Next Step* decides the coffee allocation).
   - **Fields** (labels, show/hide, required, up to five extra fields per crop).
   - **Lists** (operators, vehicles, drivers…, and which lists refuse other values).
   - **Printed Ticket** (logo, title, company lines, signatures, paper).

   Other crops (avocado, flowers…) are added with *Weights & Scales → Add crop from template* and listed on the
   scale that weighs them. Also check **Coffee Settings → Weighbridge**: tolerance 5 kg, dispatch tolerance 2 %.
5. Give the people who allocate **Coffee Receiver** or **Coffee Harvest Manager**. Give the
   weighbridge supervisor **Weighbridge Supervisor**: they can edit Weights & Scales (not the weather settings).
   - Migrate gives the allocator roles read on Weighbridge Ticket (as Custom DocPerm rows).
   - Coffee Receiver gets read on Harvest Pickup from the doctype itself. On a site that has already customised
     Harvest Pickup's permissions, such as live, migrate adds that read as a custom row instead.
   - Allocating moves the pickups itself, so no Harvest Pickup write is needed. The pickups' *Weigh by
     Ticket* and *Unweigh* buttons are refused outside an allocation: cancel the allocation to unweigh.
   - **Receive** is a different case: it submits the pickup. The person who receives needs
     Harvest Pickup *submit* permission, and Coffee Receiver has none today (not on live either).
     Grant it in Role Permissions, or receive as Coffee Harvest Manager.

## On the weighbridge PC
1. Build the exe with `build_exe.bat` from the `upande-weights-scales` repo on any Windows PC with
   Python, copy it to the weighbridge PC (RustDesk file transfer) and run it.
2. First-run setup: ERP URL, scale `KWB`, API key and secret. Set a supervisor PIN. The rest comes from the ERP.
   If the PIN is forgotten: Weights & Scales → Scales → open the scale's row → *Reset PC PIN*. The PC takes the new
   PIN at its next sync, and the row shows when it was applied.
3. **Keep V3 installed during the trial.** If the new app has a problem, the operator can go back to
   V3. Afterwards, import V3's history: Sensor Settings → *Weights & Scales → Import V3 history* (attach
   `Documents\Coffee_Weighbridge_Data\weighbridge.db`). Imported tickets are recorded only, never allocated.

## Daily use
- Operator: weigh as in V3 (first weight, waiting vehicles, second weight, print). Nothing else.
- Coffee office: `/coffee-weighbridge`, then **To allocate**, then **Allocate**. For cherry, pick the pickups
  on the truck. The split by buckets is proposed and can be edited.
- Watch the sync chip. "N waiting on PC" that doesn't go down means the PC is offline.

## Movements, pickups and auto-allocation: go-live (Endebess)
All of this is OFF until **Trip links** is switched on for the scale. Until then the PC and the ERP work as before.

### For the farm office (plain words)
- **What changes at the bridge.** For a linked trip the operator now picks what the truck carries before it is
  weighed: the pickups for cherry, the bin for parchment going to or from the dry mill, both bins for a
  bin-to-bin move, the booking for an outgrower. If the load is not on the list, the operator picks
  "Not in the list" and the ticket waits for you in the usual way.
- **What the system now does by itself.** Cherry: the pickups are marked Weighed and share the ticket kg by
  debes. Bins to dry mill: the intake is posted on that week's estate order and the kg leave the bin. Bin to
  bin: the move is posted. Outgrower: the intake is posted on the booked order. You do not allocate these.
- **What stays with you.** Tables to bins is never automatic. Allocate it on the Drying Assignment (one bin per
  trip). A coffee type can take several trips, so **tick "Last load off these tables" on the final trip** from
  that Drying Assignment. When that box is ticked and every coffee type loaded on the tables has been taken off,
  the Drying Assignment closes itself. If you leave the box unticked, it stays open (you can still close it by
  hand, as today).
- **"To check".** If something does not fit (a pickup already weighed, a bin that does not hold that much), the
  ticket stays under *To allocate* with a "To check:" note and nothing is posted. Fix the cause and allocate it
  by hand.
- **Full bin.** The operator is warned that a bin is full but is never stopped from weighing.
- **Amending a cancelled Drying Assignment.** Delete the old type-removal rows first. They are copied across
  on amend and would be counted twice if the ticket is allocated again.
- **Undoing a Drying Assignment that closed itself.** Cancel the Drying Assignment first, then its weighbridge
  allocation.
- **Cancelling an allocation now also cancels its posted intake.** For Bins to dry mill and outgrower trips, the
  Coffee Intake the allocation posted is cancelled with it (its stock goes back) and kept, cancelled, as the
  record. A draft intake that was never posted is deleted, as before.
- **Checking the store.** The supervisor opens *Bin Movements* (Daily balance, Dry mill trips, Unweighed
  moves) and *Kg per Debe by Block*. For the first week keep counting the bins by hand and compare.

### Deployment steps
1. Deploy upande_sensors and upande_coffee, then `bench --site <site> migrate`.
2. Coffee Settings → Weighbridge: set **Estate Customer** (the estate's own internal customer) and **Estate Order Item**
   (the item put on the weekly estate order that the dry-mill intakes post against) BEFORE Trip links is switched
   on. Without them every Bins → dry mill trip is flagged "To check".
3. Migrate seeds the **Coffee** crop and the coffee load types (Cherry → wet mill, Cherry → drying tables,
   Tables → storage bins, Bins → dry mill, Outgrower parchment in, Clean coffee out, Bin → bin) with their link
   kinds, once. Live's own crop Cherry and its one load type are left alone. Then add **Coffee** to scale ECE's
   crops (Coffee Settings → Weighbridge → Scales). If load types are ever added by hand instead, set each one's
   link kind, and set **Location flow = Out** on Bins → dry mill (the trip takes coffee out of the bin).
4. Disable the live Drying Assignment Server Script "Drying Assignment - fix Completed capacity recheck".
5. Give Coffee Receiver submit on Harvest Pickup (the existing trap: Receive submits the pickup).
6. Upload PC **1.2.0** (it has the trip pickers) in Sensor Settings → PC App Updates; the version typed must equal
   the exe VERSION. Install it on the ECE PC before Trip links is switched on for ECE. An older PC simply sends
   no links, so its trips wait under *To allocate* for the office as before: nothing breaks, but nothing is
   allocated by itself either.
   - Before go-live, do one real run of PC 1.2.0 against the bench ERP on scale KWB: weigh one trip of each
     kind with the pickers and check each lands in the ERP as the e2e below expects.
7. Switch **Trip links** on for scale **ECE only**. It is a tick on the scale's row in Coffee Settings → Weighbridge →
   Scales (the settings door mirrors it to Sensor Settings → Weights & Scales; either place works).
8. Phone app: the tractor is required, which needs the OTA update. Release the OTA before, or together with,
   the go-live.
9. One week of parallel running, then compare Bin Movements with a physical count of the bins.

### Checking it on the bench
`bench --site webstore.localhost execute upande_coffee.dev.e2e_weighbridge_movements.run`
pushes one trip of each kind through `wb.push` as the scale's device user (scale KWB), runs the queued
auto-allocation inline after commit, lets `wb-receiver@upande.local` allocate two Tables trips (the second
ticked Last load, which closes the Drying Assignment), runs the three
Bin Movements views and Kg per Debe as `wb.supervisor.test@example.com`, prints `OK <kind>` per step and cleans
up after itself, touching only the documents it made (pass `--kwargs "{'keep': 1}"` to keep them, `{'fail': 1}`
to force a mid-run failure). It refuses to run unless the site is developer-mode and ends in `.localhost`. Trip
links and the two Coffee Settings fields are set for the run only and restored.

## Coffee type, grade and outturn lot (2026-12-17)

### For the farm office (plain words)
- **Bins take any coffee type.** The ERP reads a bin's type from what it holds now. When a truck takes coffee
  out of a bin that holds one type, that type is used. When the bin holds several types (the Outgrower Bin
  often does), the ticket waits as "To check: BIN x holds P1 …, Mbuni …: choose the type", and the office
  picks the type on the allocation.
- **Dry mill: the operator picks the outturn lot.** On *Bins → dry mill* the operator picks the lot (e.g.
  11EM0001) from the Outturn lot list. The list is the open estate orders the office has made, newest
  first (10 at most). A new estate order shows up on the PC within 15 minutes; a cancelled or closed one
  drops off. No lot picked → "To check".
- **Outgrower and dispatch lots are filled by the ERP.** When the ticket is allocated, the booking's outturn
  number (outgrower) or the Delivery Note's lots (clean coffee out) are written onto the ticket and the
  allocation (*Outturn Lot*).
- **Grade on clean coffee out.** The operator picks the grade. If the Delivery Note carries a different grade,
  the office sees a warning when allocating; it does not stop the allocation.

### Configuration (Sensor Settings → Weights & Scales, Coffee Settings → Bins)
1. Coffee Settings → Bins: every bin warehouse (BIN 1–12, Outgrower Bin), **Parchment Type blank**, active.
   A bin given a type keeps that fixed type (the old behaviour).
2. Outgrower parchment in: Ask Item on, Items = the parchment type items; Ask Batch off.
3. Clean coffee out: Ask Item on, Items = the clean grade items; Ask Batch off.
4. Bins → dry mill: Ask Batch on. Fields: item label "Type / grade", batch label "Outturn lot".
5. The lot list (Lists → batch, crop Coffee) and its "only listed" rule are written by the ERP: on migrate
   and whenever an estate order changes. Do not edit them by hand. Because the rule is "only listed", switch
   Ask Batch off on every other coffee load type (steps 2–3) in the same change as the deploy.
6. Estate Order Item can stay blank: dry-mill trips go to the lot the operator picked. (Set, it is only the
   fallback for a ticket with no lot: the old weekly estate order.)

## Bench test kit (webstore.localhost)
- Scale `KWB` (simulator allowed); device user `weighbridge-kaitet@upande.local`; allocator
  `wb-receiver@upande.local` (Coffee Receiver). Both passwords are `admin`.
- Tests:
  - `bench --site webstore.localhost run-tests --module upande_coffee.weighbridge.test_weighbridge_allocation`
  - `… --module upande_sensors.api.test_weighbridge`
  - `… --module upande_sensors.api.test_weighbridge_import`
