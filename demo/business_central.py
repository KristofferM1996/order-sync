"""Business Central's rules, as seen in the real system, in a small copy that runs on this PC."""

import base64
import json
import re
import time
from collections import deque
from decimal import Decimal
from urllib.parse import parse_qs

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

CONDITION = re.compile(r"(\w+) (eq|ne) '((?:[^']|'')*)'(?: and |$)")
LINES = {"salesOrders": "salesOrderLines", "salesInvoices": "salesInvoiceLines"}


def matches(row, query):
    """Follows a filter such as: number eq 'King''s' and name ne ''. Raises ValueError if it is not valid."""
    place = 0
    while place < len(query):
        if not (condition := CONDITION.match(query, place)):
            raise ValueError(query)
        name, operator, value = condition.groups()
        if (str(row.get(name, "")) == value.replace("''", "'")) != (operator == "eq"):
            return False
        place = condition.end()
    return True


def decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def check_sign_in(form, certificate, address):
    """The checks Microsoft Entra ID makes before it gives out a token. Raises an error if one fails."""
    header, claims, signature = form["client_assertion"].split(".")
    certificate.public_key().verify(decode(signature), f"{header}.{claims}".encode(), padding.PKCS1v15(),
                                    hashes.SHA256())
    header, claims, now = json.loads(decode(header)), json.loads(decode(claims)), time.time()
    if not (header["alg"] == "RS256" and decode(header["x5t"]) == certificate.fingerprint(hashes.SHA1())
            and decode(header["x5t#S256"]) == certificate.fingerprint(hashes.SHA256())
            and claims["aud"] == address and claims["iss"] == claims["sub"] == form["client_id"] == "client"
            and claims["jti"] and claims["nbf"] <= now < claims["exp"] <= now + 600
            and form["grant_type"] == "client_credentials" and form["scope"].endswith("/.default")
            and form["client_assertion_type"].endswith(":jwt-bearer")):
        raise ValueError("the sign-in is not valid")


def create_business_central(certificate=None, company="Chess"):
    app = FastAPI()
    app.state.items, app.state.orders, app.state.invoices = {}, [], []
    app.state.token, app.state.sign_ins = "good", 0
    # What goes wrong with the next orders: "before" fails without saving, "after" saves and then loses the answer
    app.state.failures = deque()
    app.state.item_failures = deque()

    def problem(status, code, message, **headers):
        return JSONResponse({"error": {"code": code, "message": f"{message}  CorrelationId:  1-2-3."}}, status, headers)

    @app.post("/tenant/oauth2/v2.0/token")
    async def token(request: Request):
        form = {name: values[0] for name, values in parse_qs((await request.body()).decode()).items()}
        try:
            check_sign_in(form, certificate, str(request.url))
        except Exception:
            return JSONResponse({"error": "invalid_client"}, 401)
        app.state.sign_ins += 1
        return {"access_token": app.state.token, "expires_in": 3600}

    @app.middleware("http")
    async def check(request, call_next):
        if request.url.path.startswith("/api") and request.headers.get("authorization") != f"Bearer {app.state.token}":
            return problem(401, "Authentication_InvalidCredentials", "No")
        return await call_next(request)

    def answer(rows, request, size=100):
        query = request.query_params.get("$filter", "")
        try:
            found = [row for row in rows if matches(row, query)]
            matches({}, query)
        except ValueError:
            return problem(400, "BadRequest", f"Syntax error in {query}")
        skip = int(request.query_params.get("skip", 0))
        page = {"value": found[skip:skip + size]}
        if len(found) > skip + size:
            page["@odata.nextLink"] = str(request.url.include_query_params(skip=skip + size))
        return page

    @app.get("/api/companies")
    def companies(request: Request):
        return answer([{"id": "1", "name": company}], request)

    @app.get("/api/companies(1)/{name}")
    def rows(name: str, request: Request):
        if name == "customers":
            return answer([{"number": "WEB"}, {"number": "OTHER"}], request)
        if name == "items":
            return answer(app.state.items.values(), request)
        lines = LINES[name]
        found = app.state.orders if name == "salesOrders" else app.state.invoices
        if request.query_params.get("$expand") != lines:  # the lines only come when they are asked for
            found = [{key: value for key, value in row.items() if key != lines} for row in found]
        return answer(found, request, size=5)

    @app.post("/api/companies(1)/items")
    async def add_item(request: Request):
        failure = app.state.item_failures.popleft() if app.state.item_failures else ""
        if failure == "before":
            return problem(503, "Service", "Try later")
        item = await request.json()
        if item["number"] in app.state.items:
            return problem(400, "Internal_EntityWithSameKeyExists", "The record already exists")
        app.state.items[item["number"]] = item
        return problem(500, "Service", "Lost") if failure == "after" else JSONResponse(item, 201)

    @app.post("/api/companies(1)/salesOrders")
    async def add_order(request: Request):
        order = await request.json()
        failure = app.state.failures.popleft() if app.state.failures else ""
        if failure == "before":
            return problem(503, "Service", "Try later")
        if failure == "busy":
            return problem(429, "Application_TooManyRequests", "Too many requests", **{"Retry-After": "20"})
        if failure == "forbidden":
            return problem(400, "Internal_ServerError", "You do not have permission")
        if failure == "not json":
            return JSONResponse("<html>", 400)
        for line in order["salesOrderLines"]:
            if line["lineObjectNumber"] not in app.state.items:
                return problem(400, "Application_DialogException", "Item does not exist.")
        total = sum(line["quantity"] * Decimal(str(line["unitPrice"])) for line in order["salesOrderLines"])
        order |= {"number": str(101001 + len(app.state.orders)), "totalAmountIncludingTax": float(total)}
        app.state.orders.append(order)
        return problem(500, "Service", "Lost") if failure == "after" else JSONResponse(order, 201)

    return app
