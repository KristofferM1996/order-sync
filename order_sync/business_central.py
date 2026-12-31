"""Microsoft Dynamics 365 Business Central as the ERP system, through its API v2.0."""

import base64
import hashlib
import json
import time
import uuid
from decimal import Decimal
from pathlib import Path

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .http import ATTEMPTS, SystemUnavailable, call
from .orders import to_nok

LOGIN = "https://login.microsoftonline.com"
API = "https://api.businesscentral.dynamics.com"
FOLDER = Path.home() / ".order-sync"
# Refused because of the order itself. Everything else, such as a missing permission, stops the run.
ORDER_PROBLEMS = "Application_"


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class SignIn:
    """Signs in as the program itself. The private key stays on this PC, and only a signature is sent."""

    def __init__(self, tenant, client, key, certificate, login=LOGIN, **options):
        self.url, self.client, self.options = f"{login}/{tenant}/oauth2/v2.0/token", client, options
        self.key = serialization.load_pem_private_key(key, None)
        self.thumbprint = _encode(hashlib.sha1(certificate).digest())
        self.session, self.token, self.expires = requests.Session(), "", 0

    def _signed(self):
        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT", "x5t": self.thumbprint}
        claims = {"aud": self.url, "iss": self.client, "sub": self.client, "jti": str(uuid.uuid4()),
                  "nbf": now - 60, "exp": now + 300}
        text = ".".join(_encode(json.dumps(part).encode()) for part in (header, claims))
        return f"{text}.{_encode(self.key.sign(text.encode(), padding.PKCS1v15(), hashes.SHA256()))}"

    def __call__(self, request):
        """Lets requests add a valid token to every call. A token lasts about an hour."""
        if time.time() > self.expires - 120:
            response = call(self.session, "POST", self.url, **self.options, data={
                "grant_type": "client_credentials", "client_id": self.client, "scope": f"{API}/.default",
                "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": self._signed()})
            response.raise_for_status()
            answer = response.json()
            self.token, self.expires = answer["access_token"], time.time() + answer["expires_in"]
        request.headers["Authorization"] = f"Bearer {self.token}"
        return request


class BusinessCentral:
    def __init__(self, company, customer, auth, url=f"{API}/v2.0/production/api/v2.0", **options):
        self.customer, self.options = customer, options
        self.session = requests.Session()
        self.session.auth = auth
        companies = self._get(f"{url}/companies", {"$filter": f"name eq '{company}'"})
        if not companies:
            raise ValueError(f"Business Central has no company named {company}")
        self.url = f"{url}/companies({companies[0]['id']})"
        if not self._get(f"{self.url}/customers", {"$filter": f"number eq '{customer}'"}):
            raise ValueError(f"{company} has no customer with the number {customer}")

    @classmethod
    def from_folder(cls, company, customer, folder=FOLDER):
        """Reads the tenant, the program's ID and the key from a folder outside the repository."""
        if missing := [name for name in ("config.json", "key.pem", "cert.cer") if not (folder / name).is_file()]:
            raise ValueError(f"{folder} is missing {', '.join(missing)}. The README explains how to make them")
        settings = json.loads((folder / "config.json").read_text(encoding="utf-8-sig"))
        sign_in = SignIn(settings["tenant"], settings["client"], (folder / "key.pem").read_bytes(),
                         (folder / "cert.cer").read_bytes())
        return cls(company, customer, sign_in)

    def _get(self, url, params):
        rows = []
        while url:
            response = call(self.session, "GET", url, params=params, **self.options)
            response.raise_for_status()
            answer = response.json()
            rows += answer["value"]
            url, params = answer.get("@odata.nextLink"), None
        return rows

    def _find(self, number):
        rows = self._get(f"{self.url}/salesOrders", {"$filter": f"externalDocumentNumber eq '{number}'"})
        if len(rows) > 1:
            raise ValueError(f"Business Central has {len(rows)} orders with the number {number}")
        return rows[0] if rows else None

    def send(self, order, lines):
        """Returns (order number in Business Central, "") or (None, reason) if it does not accept the order.

        Business Central happily makes a second order with the same external number. So we look before every
        attempt, and an answer that was lost is found again instead of sent again.
        """
        number = order["order_no"]
        body = {
            "externalDocumentNumber": number, "customerNumber": self.customer, "shipToContact": order["customer_no"],
            "orderDate": order["ordered_at"][:10], "pricesIncludeTax": True,
            # The lines are part of the same call, so an order can never arrive with only some of them.
            "salesOrderLines": [{"lineType": "Item", "lineObjectNumber": line.sku, "quantity": line.quantity,
                                 "unitPrice": float(to_nok(line.unit_price_ore))} for line in lines],
        }
        for attempt in range(1, ATTEMPTS + 1):
            known = self._find(number)
            if known:
                return known["number"], ""
            try:
                response = call(self.session, "POST", f"{self.url}/salesOrders", attempts=1, json=body, **self.options)
            except SystemUnavailable:
                if attempt == ATTEMPTS:
                    raise
                self.options.get("sleep", time.sleep)(2 ** (attempt - 1))
                continue
            if response.status_code == 400:
                error = response.json()["error"]
                if error["code"].startswith(ORDER_PROBLEMS):
                    return None, error["message"].split("  CorrelationId")[0]
            response.raise_for_status()
            return response.json()["number"], ""

    def orders(self):
        """Orders that came from the shop. The total is calculated by Business Central, with VAT."""
        rows = self._get(f"{self.url}/salesOrders", {
            "$filter": f"customerNumber eq '{self.customer}' and externalDocumentNumber ne ''",
            "$select": "number,externalDocumentNumber,totalAmountIncludingTax"})
        numbers = [row["externalDocumentNumber"] for row in rows]
        if twice := sorted({number for number in numbers if numbers.count(number) > 1}):
            raise ValueError(f"Business Central has more than one order with the number {', '.join(twice)}")
        for row in rows:
            total = int((Decimal(str(row["totalAmountIncludingTax"])) * 100).to_integral_value())
            yield row["externalDocumentNumber"], row["number"], total

    def add_products(self, products):
        """Adds the products that are missing. Returns how many."""
        known = {row["number"] for row in self._get(f"{self.url}/items", {"$select": "number"})}
        missing = {sku: product for sku, product in products.items() if sku not in known}
        for sku, product in missing.items():
            response = call(self.session, "POST", f"{self.url}/items", attempts=1, **self.options, json={
                "number": sku, "displayName": product["name"], "type": "Inventory", "baseUnitOfMeasureCode": "STK",
                "generalProductPostingGroupCode": "DETALJ", "inventoryPostingGroupCode": "VIDERESALG",
                "unitPrice": float(Decimal(product["price"]) / Decimal("1.25"))})
            response.raise_for_status()
        return len(missing)
