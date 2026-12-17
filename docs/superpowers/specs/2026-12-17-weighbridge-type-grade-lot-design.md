# Weighbridge tickets: coffee type, grade and outturn lot

2026-12-17. Agreed with the user in conversation.

## Why
Every weighed coffee load should say what coffee it was and, once a lot exists,
which outturn lot it belongs to, without extra typing at the bridge that nobody checks.

## Decisions (user)
- **Bins hold any type.** A bin is filled with whatever is available, so a bin's
  type is what its stock holds now, never a fixed type in settings.
- **Mixed bin → office.** When coffee leaves a bin that holds several types, the
  office picks the type on the allocation (no PC change).
- **Outturn lot is written by the ERP from links** for outgrower loads (the booking)
  and clean coffee out (the Delivery Note's lots).
- **Dry mill: the operator assigns the lot.** On *Bins → dry mill* the operator picks
  the outturn lot from a list of the office's open estate orders. The office keeps
  making estate orders by hand, as today. (Replaces the 12-09 "one ERP-made estate
  order per week" rule and the Estate Order Item setting for this flow.)
- **Grade at the bridge.** On *Clean coffee out* the operator picks the grade item.

## Approaches considered (dry-mill lot)
- Newest open estate order automatically: no operator step, but a trip can land on
  the wrong lot when the office keeps two lots open (seen on live: 09EM0010 still
  received on 12-08 after 10EM0001 existed).
- ERP-made order per week (built 12-09): lots follow calendar weeks, not the
  office's lots; the office's orders would stop receiving trips.
- **Operator picks from a list (chosen):** the PC already supports a pick list on
  Batch / lot with "only listed"; the ERP keeps the list current. No new PC build.

## Design
1. **Type from bin stock** (`post_harvest/bins.py`): a bin's parchment item is, in
   order, its fixed type in Coffee Settings → Bins when one is set, else the one
   parchment type it holds now. No stock or several types → a clear error that the
   auto-allocation turns into the ticket's "To check:" note. Used by Bins → dry mill
   and Bin → bin.
2. **Dry-mill lot**: auto-allocation finds the estate Sales Order whose
   `custom_outturn_number` = ticket `batch` (submitted, estate customer, not
   closed). Missing / unknown lot → "To check: ...". The office form pre-fills the
   Sales Order from the ticket's lot, and the bin + type from the links.
3. **Lot list kept current**: on submit / cancel / close / reopen of an estate
   Sales Order, the ERP rewrites the Coffee crop's `batch` list in Sensor Settings
   → Lists with the newest open estate lots (my call: 10), and keeps a List rule
   "only listed" on `batch`. Never fails the Sales Order: errors are logged.
4. **Lot onto the ticket**: when an allocation is submitted, the outturn of its
   Sales Order (intakes) or of its Delivery Note's batches (dispatch) is stored on
   the allocation (`outturn`) and written into the ticket's Batch / lot when that is
   empty. Cancelling clears what it wrote.
5. **Grade check** (my call): on Clean coffee out, a grade picked at the bridge that
   is not on the Delivery Note gives a warning, not a block.
6. **Office form**: Bin → bin shows the type and bin columns (they were hidden).

## Live configuration (after deploy + migrate)
- Coffee Settings → Bins: BIN 1–12 and Outgrower Bin, type blank, active.
- Outgrower parchment in: ask item, items = the parchment type items; ask batch off.
- Clean coffee out: ask item, items = Coffee Grade AA/AB/PB/C/T/TT/E/HE; ask batch off.
- Bins → dry mill keeps ask batch. Field labels: item "Type / grade", batch "Outturn lot".
- Trip links ON for ECE.

## Not doing
- No outturn on cherry or tables loads (none exists yet).
- No PC app change.
