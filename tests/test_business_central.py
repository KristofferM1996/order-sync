"""Business Central's rules, as seen in the real system, in a small copy that runs on this PC."""

import base64
import datetime as dt
import json
import re
from collections import deque
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from demo.systems import DATA, SHOP_KEY, Running, create_shop
from order_sync.business_central import BusinessCentral, SignIn
from order_sync.database import Database
from order_sync.sync import compare, fetch, send
from order_sync.systems import Shop

PRODUCTS = json.loads((DATA / "products.json").read_text(encoding="utf-8"))


def create_business_central(public_key):
    app = FastAPI()
    app.state.items, app.state.orders, app.state.sign_ins = {}, [], 0
    app.state.failures = deque()  # "before" fails without saving, "after" saves and then loses the answer

    def problem(status, code, message):
        return JSONResponse({"error": {"code": code, "message": f"{message}  CorrelationId:  1-2-3."}}, status)

    @app.post("/tenant/oauth2/v2.0/token")
    async def token(request: Request):
        text, signature = parse_qs((await request.body()).decode())["client_assertion"][0].rsplit(".", 1)
        signature = base64.urlsafe_b64decode(signature + "==")
        public_key.verify(signature, text.encode(), padding.PKCS1v15(), hashes.SHA256())
        app.state.sign_ins += 1
        return {"access_token": "good", "expires_in": 3600}

    @app.middleware("http")
    async def check(request, call_next):
        if request.url.path.startswith("/api") and request.headers.get("authorization") != "Bearer good":
            return problem(401, "Authentication_InvalidCredentials", "No")
        return await call_next(request)

    @app.get("/api/companies")
    def companies(request: Request):
        return {"value": [{"id": "1"}] if "'Chess'" in request.query_params["$filter"] else []}

    @app.get("/api/companies(1)/{name}")
    def rows(name: str, request: Request):
        query = request.query_params.get("$filter", "")
        if name == "customers":
            return {"value": [{"number": "WEB"}] if "'WEB'" in query else []}
        if name == "items":
            return {"value": list(app.state.items.values())}
        found = app.state.orders
        if number := re.match(r"externalDocumentNumber eq '(.*)'", query):
            found = [order for order in found if order["externalDocumentNumber"] == number[1]]
        skip = int(request.query_params.get("skip", 0))
        page = {"value": found[skip:skip + 5]}
        if len(found) > skip + 5:
            page["@odata.nextLink"] = str(request.url.include_query_params(skip=skip + 5))
        return page

    @app.post("/api/companies(1)/items")
    async def add_item(request: Request):
        item = await request.json()
        app.state.items[item["number"]] = item
        return JSONResponse(item, 201)

    @app.post("/api/companies(1)/salesOrders")
    async def add_order(request: Request):
        order = await request.json()
        failure = app.state.failures.popleft() if app.state.failures else ""
        if failure == "before":
            return problem(503, "Service", "Try later")
        if failure == "forbidden":
            return problem(400, "Internal_ServerError", "You do not have permission")
        for line in order["salesOrderLines"]:
            if line["lineObjectNumber"] not in app.state.items:
                return problem(400, "Application_DialogException", "Item does not exist.")
        total = sum(line["quantity"] * line["unitPrice"] for line in order["salesOrderLines"])
        order |= {"number": str(101001 + len(app.state.orders)), "totalAmountIncludingTax": total}
        app.state.orders.append(order)
        return problem(500, "Service", "Lost") if failure == "after" else JSONResponse(order, 201)

    return app


@pytest.fixture(scope="module")
def identity():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name, now = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")]), dt.datetime.now(dt.UTC)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(1).not_valid_before(now).not_valid_after(now + dt.timedelta(1))
                   .sign(key, hashes.SHA256()))
    encoding = serialization.Encoding
    pem = key.private_bytes(encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return SimpleNamespace(public=key.public_key(), pem=pem, certificate=certificate.public_bytes(encoding.DER))


@pytest.fixture
def world(identity):
    app, waits = create_business_central(identity.public), []
    with Running(create_shop()) as shop_url, Running(app) as url:
        sign_in = SignIn("tenant", "client", identity.pem, identity.certificate, login=url, sleep=waits.append)

        def connect(company="Chess", customer="WEB"):
            return BusinessCentral(company, customer, sign_in, url=f"{url}/api", sleep=waits.append)

        erp, database = connect(), Database(":memory:")
        erp.add_products(PRODUCTS)

        def run():
            return (fetch(Shop(shop_url, SHOP_KEY), database), dict(send(erp, database)), compare(erp, database))

        yield SimpleNamespace(state=app.state, erp=erp, database=database, run=run, connect=connect, waits=waits)
        database.close()


def test_every_order_arrives_once_and_the_totals_match(world):
    assert world.run() == (24, {"sent": 22, "refused": 1}, [])
    assert world.run() == (0, {}, [])
    assert len(world.state.orders) == 22
    assert world.state.sign_ins == 1, "one token is used for all the calls"
    assert ("W10018", "refused by the ERP: Item does not exist.") in [
        (row[0], row[3]) for row in world.database.report("review")[1]]


def test_a_lost_answer_is_found_again_instead_of_sent_again(world):
    world.state.failures.extend(["after", "before", "before"])
    assert world.run() == (24, {"sent": 22, "refused": 1}, [])
    assert len(world.state.orders) == 22
    assert world.waits == [1, 1, 2]


def test_a_problem_that_is_not_about_the_order_stops_the_run(world):
    world.state.failures.append("forbidden")
    with pytest.raises(requests.HTTPError):
        world.run()
    assert len(world.database.ready()) == 23, "no order is blamed for it"


def test_an_order_that_is_there_twice_stops_the_run(world):
    world.run()
    world.state.orders.append(world.state.orders[0])
    with pytest.raises(ValueError, match="2 orders with the number"):
        world.erp._find(world.state.orders[0]["externalDocumentNumber"])
    with pytest.raises(ValueError, match="more than one order"):
        compare(world.erp, world.database)


def test_a_wrong_company_or_customer_is_found_before_anything_is_sent(world):
    with pytest.raises(ValueError, match="no company named Nope"):
        world.connect(company="Nope")
    with pytest.raises(ValueError, match="no customer with the number 1"):
        world.connect(customer="1")


def test_products_are_only_added_once(world):
    assert world.erp.add_products(PRODUCTS) == 0
    assert world.state.items["BRETT-TRE"]["unitPrice"] == 719.2, "the price in Business Central is without VAT"


def test_missing_key_files_are_named(tmp_path):
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="is missing key.pem, cert.cer"):
        BusinessCentral.from_folder("CRONUS NO", "C1", tmp_path)
