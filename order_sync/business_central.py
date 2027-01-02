"""Microsoft Dynamics 365 Business Central as the ERP system, through its API v2.0."""

import base64
import json
import time
import uuid
from collections import Counter
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .http import Client, call
from .orders import ErpOrder, Line, Receipt, round_to_ore, to_nok

LOGIN = "https://login.microsoftonline.com"
API = "https://api.businesscentral.dynamics.com"
FOLDER = Path.home() / ".order-sync"
# Refused because of the order itself. Everything else, such as a missing permission, stops the run.
ORDER_PROBLEMS = "Application_"


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _text(value):
    """Text in a filter. Without the double apostrophes, King's Chess would end the text too early."""
    return "'" + value.replace("'", "''") + "'"


def _answer(response, field):
    response.raise_for_status()
    answer = response.json()
    if not isinstance(answer, dict) or field not in answer:
        raise ValueError(f"the answer from {response.url.split('?')[0]} has no {field}")
    return answer


def read_certificate(data):
    """A .cer file can be binary (DER) or text (PEM). Both are fine."""
    try:
        pem = data.lstrip().startswith(b"-----BEGIN")
        return x509.load_pem_x509_certificate(data) if pem else x509.load_der_x509_certificate(data)
    except ValueError:
        raise ValueError("cert.cer is not a certificate") from None


class SignIn(Client):
    """Signs in as the program itself. The private key stays on this PC, and only a signature is sent."""

    def __init__(self, tenant, client, key, certificate, login=LOGIN, **options):
        super().__init__(**options)
        self.url, self.client = f"{login}/{tenant}/oauth2/v2.0/token", client
        try:
            self.key = serialization.load_pem_private_key(key, None)
        except (TypeError, ValueError):
            raise ValueError("key.pem is not a private key without a password") from None
        self.certificate = read_certificate(certificate)
        self.token, self.expires = "", 0

    def _signed(self):
        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT", "x5t": _encode(self.certificate.fingerprint(hashes.SHA1())),
                  "x5t#S256": _encode(self.certificate.fingerprint(hashes.SHA256()))}
        claims = {"aud": self.url, "iss": self.client, "sub": self.client, "jti": str(uuid.uuid4()),
                  "nbf": now - 60, "exp": now + 300}
        text = ".".join(_encode(json.dumps(part).encode()) for part in (header, claims))
        return f"{text}.{_encode(self.key.sign(text.encode(), padding.PKCS1v15(), hashes.SHA256()))}"

    def renew(self):
        """Forgets the token, so the next call gets a new one."""
        self.token = ""

    def __call__(self, request):
        """Lets requests add a valid token to every call. A token lasts about an hour."""
        if not self.token or time.monotonic() > self.expires - 120:
            answer = _answer(call(self.session, "POST", self.url, **self.options, data={
                "grant_type": "client_credentials", "client_id": self.client, "scope": f"{API}/.default",
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": self._signed()}), "access_token")
            self.token, self.expires = answer["access_token"], time.monotonic() + int(answer.get("expires_in", 0))
        request.headers["Authorization"] = f"Bearer {self.token}"
        return request


class BusinessCentral(Client):
    def __init__(self, company, customer, auth, environment="production", url=None, **options):
        super().__init__(**options)
        self.customer, self.session.auth = customer, auth
        self.identity = f"Business Central, {environment}, {company}, customer {customer}"
        url = url or f"{API}/v2.0/{quote(environment, safe='')}/api/v2.0"
        companies = self._get(f"{url}/companies", {"$filter": f"name eq {_text(company)}"})
        if not companies:
            raise ValueError(f"Business Central has no company named {company}")
        self.url = f"{url}/companies({companies[0]['id']})"
        if not self._get(f"{self.url}/customers", {"$filter": f"number eq {_text(customer)}"}):
            raise ValueError(f"{company} has no customer with the number {customer}")

    @classmethod
    def from_folder(cls, company, customer, environment="production", folder=FOLDER):
        """Reads the tenant, the program's ID and the key from a folder outside the repository."""
        if missing := [name for name in ("config.json", "key.pem", "cert.cer") if not (folder / name).is_file()]:
            raise ValueError(f"{folder} is missing {', '.join(missing)}. The README explains how to make them")
        settings = json.loads((folder / "config.json").read_text(encoding="utf-8-sig"))
        if not isinstance(settings, dict) or not settings.get("tenant") or not settings.get("client"):
            raise ValueError(f"{folder / 'config.json'} must have both tenant and client")
        sign_in = SignIn(settings["tenant"], settings["client"], (folder / "key.pem").read_bytes(),
                         (folder / "cert.cer").read_bytes())
        return cls(company, customer, sign_in, environment)

    def close(self):
        super().close()
        if isinstance(self.session.auth, Client):
            self.session.auth.close()

    def _call(self, method, url, **kwargs):
        answer = call(self.session, method, url, **self.options, **kwargs)
        if getattr(answer, "status_code", None) == 401 and hasattr(self.session.auth, "renew"):
            # The token can be withdrawn before its time is up. One new one is enough to know.
            self.session.auth.renew()
            answer = call(self.session, method, url, **self.options, **kwargs)
        return answer

    def _get(self, url, params):
        rows = []
        while url:
            answer = _answer(self._call("GET", url, params=params), "value")
            rows += answer["value"]
            url, params = answer.get("@odata.nextLink"), None
        return rows

    def find(self, number):
        """The order with this number from the shop, or None."""
        found = self._orders(f"externalDocumentNumber eq {_text(number)}")
        if len(found) > 1:
            raise ValueError(f"Business Central has {len(found)} orders with the number {number}")
        return found[0] if found else None

    def orders(self):
        """Orders that came from the shop. The total is calculated by Business Central, with VAT."""
        found = self._orders("externalDocumentNumber ne ''")
        counted = Counter(order.order_no for order in found)
        if twice := sorted(number for number, count in counted.items() if count > 1):
            raise ValueError(f"Business Central has more than one order with the number {', '.join(twice)}")
        return found

    def _orders(self, which):
        """Only for our customer. Another customer can use the same number for something else.

        An order that is fully invoiced is moved from the orders to the invoices, and can have several of them.
        """
        where = f"customerNumber eq {_text(self.customer)} and {which}"
        # A list, because Business Central's own numbers are what tells two orders apart.
        found = [self._read(row, row["number"], "salesOrderLines") for row in self._rows("salesOrders", where)]
        open_orders, invoiced = {order.erp_no for order in found}, {}
        for row in self._rows("salesInvoices", where):
            number = row.get("orderNumber")
            if number and number not in open_orders:
                part, before = self._read(row, number, "salesInvoiceLines"), invoiced.get(number)
                invoiced[number] = part if not before else ErpOrder(
                    part.order_no, number, part.customer_no, before.total_ore + part.total_ore,
                    before.lines + part.lines)
        return found + list(invoiced.values())

    def _rows(self, name, where):
        return self._get(f"{self.url}/{name}", {
            "$filter": where, "$expand": "salesOrderLines" if name == "salesOrders" else "salesInvoiceLines"})

    def _read(self, row, number, lines):
        return ErpOrder(row["externalDocumentNumber"], number, row.get("shipToContact") or "",
                        round_to_ore(row["totalAmountIncludingTax"]), tuple(
                            Line(line["lineObjectNumber"], _whole(line["quantity"]), round_to_ore(line["unitPrice"]))
                            for line in row.get(lines, []) if line.get("lineType") == "Item"))

    def send(self, order, lines):
        """Business Central happily makes a second order with the same external number. So we look before every
        attempt, and an answer that was lost is found again instead of sent again.
        """
        number = order["order_no"]
        if existing := self.find(number):
            return Receipt(existing.erp_no, existing=existing)
        answer = self._call("POST", f"{self.url}/salesOrders", before_retry=lambda: self.find(number), json={
            "externalDocumentNumber": number, "customerNumber": self.customer, "shipToContact": order["customer_no"],
            "orderDate": order["order_date"], "pricesIncludeTax": True,
            # The lines are part of the same call, so an order can never arrive with only some of them.
            "salesOrderLines": [{"lineType": "Item", "lineObjectNumber": line.sku, "quantity": line.quantity,
                                 "unitPrice": float(to_nok(line.unit_price_ore))} for line in lines],
        })
        if isinstance(answer, ErpOrder):
            return Receipt(answer.erp_no, existing=answer)
        if answer.status_code == 400 and (reason := _order_problem(answer)):
            return Receipt(reason=reason)
        return Receipt(_answer(answer, "number")["number"])

    def add_products(self, products):
        """Adds the products that are missing. Returns how many."""
        known = {row["number"] for row in self._get(f"{self.url}/items", {"$select": "number"})}
        missing = {sku: product for sku, product in products.items() if sku not in known}
        for sku, product in missing.items():
            where = {"$select": "number", "$filter": f"number eq {_text(sku)}"}
            answer = self._call("POST", f"{self.url}/items", json={
                "number": sku, "displayName": product["name"], "type": "Inventory", "baseUnitOfMeasureCode": "STK",
                "generalProductPostingGroupCode": "DETALJ", "inventoryPostingGroupCode": "VIDERESALG",
                "unitPrice": float(Decimal(product["price"]) / Decimal("1.25"))},
                before_retry=lambda where=where: self._get(f"{self.url}/items", where))
            if not isinstance(answer, list):  # a list means that a lost answer was found again
                answer.raise_for_status()
        return len(missing)


def _whole(number):
    """2.0 -> 2. A person can have changed the quantity to 2.5 in Business Central."""
    return int(number) if number == int(number) else number


def _order_problem(response):
    """Why Business Central refused the order, or nothing if the order is not the problem."""
    try:
        error = response.json()["error"]
        if error["code"].startswith(ORDER_PROBLEMS):
            return error["message"].split("  CorrelationId")[0]
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return ""
