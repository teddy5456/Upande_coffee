# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Sun dryer (solar dryer) monitor: reads the dryer's sensor API.

The API returns one JSON object of readings, each {"value": "<text>", "epoch": <unix s>}:
AIR_TEMPERATURE, AIR_HUMIDITY, LIGHT_INTENSITY, VPD, battery levels, fan/valve
positions, firmware and ids. The address is set in Coffee Settings → Sun Dryer
(never taken from the browser), so this page can only call that one API.

Scaling, as read from the sample of 11 Dec 2026 (confirm with the supplier):
temperature and humidity are sent in tenths (450 = 45.0 °C, 111 = 11.1 %),
battery levels in millivolts (4250 = 4.25 V), light in lux, VPD in kPa."""

import time

import frappe
import requests
from frappe import _
from frappe.utils import flt

# key -> (label, group, unit, divide by)
FIELDS = {
	"AIR_TEMPERATURE": ("Air temperature", "climate", "°C", 10),
	"AIR_HUMIDITY": ("Air humidity", "climate", "%", 10),
	"VPD": ("Vapour pressure deficit", "climate", "kPa", 1),
	"LIGHT_INTENSITY": ("Light", "climate", "lux", 1),
	"SOIL_MOISTURE": ("Moisture probe", "climate", "", 1),
	"FAN_POSITION": ("Fan", "control", "", 1),
	"VALVE_POSITION": ("Valve", "control", "", 1),
	"WATER_DISPENSED": ("Water dispensed", "control", "", 1),
	"EVENT": ("Last event code", "control", "", 1),
	"SUBID_ACTUATOR_TRIGGER": ("Actuator trigger", "control", "", 1),
	"SHIELD_BATTERY_LEVEL": ("Controller battery", "device", "V", 1000),
	"SPEAR_BATTERY_LEVEL": ("Sensor probe battery", "device", "V", 1000),
	"SHIELD_FW_VERSION": ("Controller firmware", "device", "", None),
	"SPEAR_FW_VERSION": ("Probe firmware", "device", "", None),
	"SHIELD_ID": ("Controller id", "device", "", None),
	"SPEAR_ID": ("Probe id", "device", "", None),
	"DEVICE TYPE": ("Device type", "device", "", None),
	"STORE_TIMESTAMP": ("Device clock", "device", "", None),
	"SPEAR_DATA": ("Probe raw packet", "raw", "", None),
}
STALE_AFTER_S = 3600


def _settings():
	s = frappe.get_cached_doc("Coffee Settings")
	url = (s.get("sundryer_api_url") or "").strip()
	token = s.get_password("sundryer_api_token", raise_exception=False) if s.get("sundryer_api_token") else None
	return url, token, (s.get("sundryer_name") or "Sun Dryer")


def parse(payload, now=None):
	"""Readings in display form, newest-first metadata, stale flags."""
	now = now or time.time()
	rows = []
	for key, item in (payload or {}).items():
		if not isinstance(item, dict):
			continue
		raw, epoch = item.get("value"), flt(item.get("epoch")) or None
		label, group, unit, div = FIELDS.get(key, (key.replace("_", " ").title(), "other", "", None))
		value = raw
		if div:
			try:
				value = round(float(raw) / div, 3)
			except (TypeError, ValueError):
				value = raw
		age = (now - epoch) if epoch else None
		rows.append({"key": key, "label": label, "group": group, "unit": unit, "raw": raw, "value": value,
			"epoch": epoch, "age_s": age, "stale": bool(age is not None and age > STALE_AFTER_S)})
	order = list(FIELDS)
	rows.sort(key=lambda r: (order.index(r["key"]) if r["key"] in order else 99, r["key"]))
	fresh = [r["epoch"] for r in rows if r["epoch"]]
	return {"readings": rows, "last_epoch": max(fresh) if fresh else None}


@frappe.whitelist()
def get_reading():
	frappe.has_permission("Coffee Settings", "read", throw=False) or frappe.only_for(
		["System Manager", "Coffee Harvest Manager", "Coffee Harvest User", "Stock User"])
	url, token, name = _settings()
	if not url:
		return {"configured": False, "name": name}
	headers = {"Accept": "application/json"}
	if token:
		headers["Authorization"] = token if " " in token else f"Bearer {token}"
	try:
		r = requests.get(url, headers=headers, timeout=10)
		r.raise_for_status()
		payload = r.json()
	except Exception as e:
		return {"configured": True, "name": name, "error": _("The sun dryer API did not answer: {0}").format(str(e)[:200])}
	out = parse(payload)
	out.update(configured=True, name=name, fetched_at=time.time())
	return out
