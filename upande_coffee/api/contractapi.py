# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Estate coffee sales contracts: hold clean lots for a buyer, load trucks against them."""


def lot_outturn(batch, item_code):
	"""The outturn a lot belongs to, read from its batch name ({outturn}-{grade item code}).
	Item codes contain spaces and have no fixed prefix, so the item code is cut off the end, never the name split."""
	return batch.rsplit("-" + item_code, 1)[0]
