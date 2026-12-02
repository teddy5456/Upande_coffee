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
Everything about weighing is set up in one place: **Upande Sensors Settings → Weights & Scales**.
The PC app pulls it and cannot change it while it is connected to the ERP.

1. Deploy `upande_sensors` (branch `austin`) and `upande_coffee` (branch `weighbridge`), then `bench migrate`.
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
   V3. Afterwards, import V3's history: Upande Sensors Settings → *Weights & Scales → Import V3 history* (attach
   `Documents\Coffee_Weighbridge_Data\weighbridge.db`). Imported tickets are recorded only, never allocated.

## Daily use
- Operator: weigh as in V3 (first weight, waiting vehicles, second weight, print). Nothing else.
- Coffee office: `/coffee-weighbridge`, then **To allocate**, then **Allocate**. For cherry, pick the pickups
  on the truck. The split by buckets is proposed and can be edited.
- Watch the sync chip. "N waiting on PC" that doesn't go down means the PC is offline.

## Bench test kit (webstore.localhost)
- Scale `KWB` (simulator allowed); device user `weighbridge-kaitet@upande.local`; allocator
  `wb-receiver@upande.local` (Coffee Receiver). Both passwords are `admin`.
- Tests:
  - `bench --site webstore.localhost run-tests --module upande_coffee.weighbridge.test_weighbridge_allocation`
  - `… --module upande_sensors.api.test_weighbridge`
  - `… --module upande_sensors.api.test_weighbridge_import`
