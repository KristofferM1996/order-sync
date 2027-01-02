"""Everything that knows how the web shop's and the XML ERP's APIs work."""

import xml.etree.ElementTree as ET
from urllib.parse import quote

from .http import Client, call
from .orders import ErpOrder, Line, Receipt, to_ore, to_xml


class Shop(Client):
    def __init__(self, url, key, **options):
        super().__init__(**options)
        self.url = url
        self.session.headers["Authorization"] = f"Bearer {key}"

    def pages(self, updated_since):
        """Yields lists of orders, sorted by when they were last changed."""
        params = {"updated_since": updated_since}
        while True:
            response = call(self.session, "GET", f"{self.url}/orders", params=params, **self.options)
            response.raise_for_status()
            page = response.json()
            if not isinstance(page, dict) or not isinstance(page.get("orders"), list):
                raise ValueError("the shop's answer has no list of orders")
            yield page["orders"]
            if not page.get("next_cursor"):
                return
            params = {"cursor": page["next_cursor"]}


class Erp(Client):
    def __init__(self, url, key, **options):
        super().__init__(**options)
        self.url = self.identity = url
        self.session.headers["X-Api-Key"] = key

    def send(self, order, lines):
        """The ERP uses the order number to recognise an order it already has, so sending twice is safe."""
        xml = to_xml(order["order_no"], order["customer_no"], order["order_date"], order["total_ore"], lines)
        headers = {"Content-Type": "application/xml"}
        response = call(self.session, "POST", f"{self.url}/sales-orders", data=xml, headers=headers, **self.options)
        if response.status_code == 409 and (existing := self.find(order["order_no"])):
            return Receipt(existing.erp_no, existing=existing)
        if response.status_code in (400, 409, 422):
            try:
                return Receipt(reason=ET.fromstring(response.content).findtext("Message") or "no reason given")
            except ET.ParseError:
                pass  # not from the ERP itself, so it says nothing about the order
        return Receipt(self._read(response).attrib["erpNumber"])

    def find(self, number):
        response = call(self.session, "GET", f"{self.url}/sales-orders/{quote(number, safe='')}", **self.options)
        return None if response.status_code == 404 else self._order(self._read(response))

    def orders(self):
        for order in self._read(call(self.session, "GET", f"{self.url}/sales-orders", **self.options)):
            yield self._order(order)

    def _read(self, response):
        response.raise_for_status()
        try:
            return ET.fromstring(response.content)
        except ET.ParseError:
            raise ValueError(f"{response.url} did not answer with XML") from None

    def _order(self, order):
        lines = tuple(Line(line.attrib["sku"], int(line.attrib["quantity"]), to_ore(line.text))
                      for line in order.iter("Line"))
        return ErpOrder(order.attrib["number"], order.attrib["erpNumber"], order.findtext("Customer") or "",
                        to_ore(order.findtext("Total")), lines)
