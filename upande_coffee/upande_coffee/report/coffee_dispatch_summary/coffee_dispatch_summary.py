"""Coffee Dispatch Summary.

Mirrors the Endebess "DISPATCH, GRN & INV" spreadsheet: one row per
Delivery Note line item, showing Delivery Date, Outturn No., Grade,
Bags, Kgs, 60kg-bag equivalent, linked Sales Invoice and amount.

A `scope` filter lets the user switch between Endebess-only, No Endebess
(outgrowers only), or All.
"""

import frappe
from frappe import _


def execute(filters=None):
    filters = frappe._dict(filters or {})
    columns = get_columns()
    data = get_data(filters)
    chart = get_chart(data)
    summary = get_summary(data)
    return columns, data, None, chart, summary


def get_columns():
    return [
        {"label": _("Delivery Date"), "fieldname": "delivery_date", "fieldtype": "Date", "width": 105},
        {"label": _("Outturn No."), "fieldname": "outturn_number", "fieldtype": "Link", "options": "Outturn Statement", "width": 120},
        {"label": _("Grower"), "fieldname": "grower", "fieldtype": "Data", "width": 180},
        {"label": _("Source"), "fieldname": "source", "fieldtype": "Data", "width": 90},
        {"label": _("Grade"), "fieldname": "grade", "fieldtype": "Data", "width": 70},
        {"label": _("Bags"), "fieldname": "bags", "fieldtype": "Float", "precision": 0, "width": 70},
        {"label": _("Kgs"), "fieldname": "kgs", "fieldtype": "Float", "precision": 1, "width": 95},
        {"label": _("60kg Bag Equiv."), "fieldname": "bags_60kg", "fieldtype": "Float", "precision": 2, "width": 120},
        {"label": _("Delivery Note"), "fieldname": "delivery_note", "fieldtype": "Link", "options": "Delivery Note", "width": 160},
        {"label": _("Customer"), "fieldname": "customer", "fieldtype": "Link", "options": "Customer", "width": 180},
        {"label": _("Sales Invoice"), "fieldname": "sales_invoice", "fieldtype": "Link", "options": "Sales Invoice", "width": 155},
        {"label": _("SI Status"), "fieldname": "si_status", "fieldtype": "Data", "width": 90},
        {"label": _("Rate"), "fieldname": "rate", "fieldtype": "Currency", "options": "currency", "width": 90},
        {"label": _("Amount"), "fieldname": "amount", "fieldtype": "Currency", "options": "currency", "width": 120},
        {"label": _("Currency"), "fieldname": "currency", "fieldtype": "Link", "options": "Currency", "width": 75},
    ]


def get_data(filters):
    """Clean coffee that left on a submitted Delivery Note: every DN row tied to
    an outturn (custom_outturn_number, or an {outturn}-{grade} batch). Charge
    rows (milling, handling, transport, bags) carry no outturn and drop out."""
    conditions = ["dn.docstatus = 1", "os.name IS NOT NULL"]
    params = {}

    if filters.get("from_date"):
        conditions.append("dn.posting_date >= %(from_date)s")
        params["from_date"] = filters.from_date

    if filters.get("to_date"):
        conditions.append("dn.posting_date <= %(to_date)s")
        params["to_date"] = filters.to_date

    if filters.get("customer"):
        conditions.append("dn.customer = %(customer)s")
        params["customer"] = filters.customer

    where = " AND ".join(conditions)

    # Pick ONE best Sales Invoice Item per DN line: prefer submitted
    # (docstatus=1) over draft, then most-recent SI by name.
    rows = frappe.db.sql(
        f"""
        SELECT
            dn.name                          AS delivery_note,
            dn.posting_date                  AS delivery_date,
            dn.customer                      AS customer,
            dn.currency                      AS currency,
            dni.name                         AS dni_name,
            dni.item_code                    AS item_code,
            dni.custom_no_of_bags            AS no_of_bags,
            COALESCE(dni.stock_qty, dni.qty) AS kgs_raw,
            dni.qty                          AS qty,
            dni.uom                          AS uom,
            dni.rate                         AS rate,
            dni.amount                       AS amount,
            dni.against_sales_invoice        AS si_from_item,
            (
                SELECT sii.parent
                FROM `tabSales Invoice Item` sii
                WHERE sii.delivery_note = dn.name
                  AND sii.dn_detail   = dni.name
                  AND sii.docstatus  != 2
                ORDER BY sii.docstatus DESC, sii.creation DESC
                LIMIT 1
            )                                AS si_from_lookup,
            (
                SELECT sii.docstatus
                FROM `tabSales Invoice Item` sii
                WHERE sii.delivery_note = dn.name
                  AND sii.dn_detail   = dni.name
                  AND sii.docstatus  != 2
                ORDER BY sii.docstatus DESC, sii.creation DESC
                LIMIT 1
            )                                AS si_docstatus,
            os.name                          AS outturn_number,
            os.grower                        AS grower
        FROM `tabDelivery Note` dn
        JOIN `tabDelivery Note Item` dni ON dni.parent = dn.name
        LEFT JOIN `tabOutturn Statement` os
            ON os.docstatus = 1
           AND os.name = COALESCE(NULLIF(dni.custom_outturn_number, ''),
                                  SUBSTRING_INDEX(NULLIF(dni.batch_no, ''), '-', 1))
        WHERE {where}
        ORDER BY dn.posting_date DESC, dn.name, dni.idx
        """,
        params,
        as_dict=True,
    )

    from upande_coffee.ownership import internal_customers, is_outgrower_outturn

    suffix = frappe.db.get_single_value("Coffee Settings", "endebess_og_suffix") or "-OG"
    bag_kg = frappe.db.get_single_value("Coffee Settings", "bag_weight_kg") or 60
    internal = internal_customers()
    grades, outgrower = {}, {}

    def grade_of(outturn, item_code):
        if outturn not in grades:
            grades[outturn] = {
                (g.item_code or g.grade): g.grade
                for g in frappe.get_all("Outturn Details", filters={"parent": outturn, "parenttype": "Outturn Statement"},
                                        fields=["grade", "item_code"])
            }
        base = item_code[: -len(suffix)] if suffix and item_code.endswith(suffix) else item_code
        return grades[outturn].get(base)

    scope = (filters.get("scope") or "All").lower()
    want_grade = (filters.get("grade") or "").upper().strip()
    si_label = {0: "Draft", 1: "Submitted"}
    result = []
    for r in rows:
        grade = grade_of(r.outturn_number, r.item_code or "")
        if not grade:
            continue  # not one of the outturn's grades (a charge row that carried the outturn)
        grade_up = grade.upper().strip()
        if want_grade and grade_up != want_grade and not grade_up.endswith(" " + want_grade):
            continue

        if r.outturn_number not in outgrower:
            outgrower[r.outturn_number] = is_outgrower_outturn(
                frappe.get_doc("Outturn Statement", r.outturn_number), internal)
        is_estate = not outgrower[r.outturn_number]
        if scope == "endebess only" and not is_estate:
            continue
        if scope == "no endebess" and is_estate:
            continue

        kgs = float(r.kgs_raw or 0)
        if r.uom and r.uom.lower() in ("bag", "bags"):
            kgs = kgs if kgs != float(r.qty or 0) else float(r.qty or 0) * bag_kg
        bags = float(r.no_of_bags) if r.no_of_bags else (kgs // bag_kg)

        sales_invoice = r.si_from_item or r.si_from_lookup
        si_status = ""
        if sales_invoice:
            si_status = si_label.get(r.si_docstatus, "Draft") if r.si_docstatus is not None else ""

        result.append({
            "delivery_date":   r.delivery_date,
            "outturn_number":  r.outturn_number,
            "grower":          r.grower or ("Endebess" if is_estate else r.customer),
            "source":          "Endebess" if is_estate else "Outgrower",
            "grade":           grade_up,
            "bags":            bags,
            "kgs":             round(kgs, 1),
            "bags_60kg":       round(kgs / 60.0, 2) if kgs else 0,
            "delivery_note":   r.delivery_note,
            "customer":        r.customer,
            "sales_invoice":   sales_invoice,
            "si_status":       si_status,
            "rate":            r.rate,
            "amount":          r.amount,
            "currency":        r.currency or "KES",
        })

    return result


def get_chart(data):
    if not data:
        return None
    grade_kg = {}
    for r in data:
        g = r["grade"] or "-"
        grade_kg[g] = grade_kg.get(g, 0) + (r.get("kgs") or 0)
    grade_kg = dict(sorted(grade_kg.items(), key=lambda x: x[1], reverse=True))
    return {
        "data": {
            "labels": list(grade_kg.keys()),
            "datasets": [{"name": "Kgs Dispatched", "values": [round(v, 1) for v in grade_kg.values()]}],
        },
        "type": "bar",
        "fieldtype": "Float",
        "colors": ["#6b4423"],
        "height": 260,
    }


def get_summary(data):
    if not data:
        return []
    total_bags = sum(r.get("bags") or 0 for r in data)
    total_kgs = sum(r.get("kgs") or 0 for r in data)
    bags_60 = sum(r.get("bags_60kg") or 0 for r in data)
    endebess_kgs = sum(r.get("kgs") or 0 for r in data if r.get("source") == "Endebess")
    outgrower_kgs = total_kgs - endebess_kgs
    invoiced = sum(r.get("amount") or 0 for r in data if r.get("sales_invoice"))

    return [
        {"value": len(data), "label": "Line Items", "datatype": "Int", "indicator": "Blue"},
        {"value": round(total_bags), "label": "Total Bags", "datatype": "Int", "indicator": "Blue"},
        {"value": round(total_kgs, 1), "label": "Total Kgs", "datatype": "Float", "indicator": "Green"},
        {"value": round(bags_60, 2), "label": "60kg Bag Equiv.", "datatype": "Float", "indicator": "Green"},
        {"value": round(endebess_kgs, 1), "label": "Endebess Kgs", "datatype": "Float", "indicator": "Orange"},
        {"value": round(outgrower_kgs, 1), "label": "Outgrower Kgs", "datatype": "Float", "indicator": "Blue"},
        {"value": round(invoiced, 2), "label": "Invoiced Amount", "datatype": "Currency", "indicator": "Green"},
    ]
