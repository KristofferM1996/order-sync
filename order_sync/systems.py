"""Everything that knows how the two systems' APIs work."""

import xml.etree.ElementTree as ET

import requests

from .http import call
from .orders import to_ore, to_xml


class Shop:
    def __init__(self, url, key, **options):
        self.url, self.options = url, options
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {key}"

    def pages(self, updated_since):
        """Yields lists of orders, sorted by when they were last changed."""
        params = {"updated_since": updated_since}
        while True:
            response = call(self.session, "GET", f"{self.url}/orders", params=params, **self.options)
            response.raise_for_status()
            page = response.json()
            yield page["orders"]
            if not page["next_cursor"]:
                return
            params = {"cursor": page["next_cursor"]}


class Erp:
    def __init__(self, url, key, **options):
        self.url, self.options = url, options
        self.session = requests.Session()
        self.session.headers["X-Api-Key"] = key

    def send(self, order, lines):
        """Returns (ERP number, "") or (None, reason) if the ERP does not accept the order.

        The ERP uses the order number to recognise an order it already has, so sending twice is safe.
        """
        xml = to_xml(order["order_no"], order["customer_no"], order["ordered_at"], order["total_ore"], lines)
        headers = {"Content-Type": "application/xml"}
        response = call(self.session, "POST", f"{self.url}/sales-orders", data=xml, headers=headers, **self.options)
        if response.status_code in (400, 409, 422):
            return None, ET.fromstring(response.content).findtext("Message") or "no reason given"
        response.raise_for_status()
        return ET.fromstring(response.content).attrib["erpNumber"], ""

    def orders(self):
        response = call(self.session, "GET", f"{self.url}/sales-orders", **self.options)
        response.raise_for_status()
        for order in ET.fromstring(response.content):
            yield order.attrib["number"], order.attrib["erpNumber"], to_ore(order.findtext("Total"))
