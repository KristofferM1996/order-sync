"""Runs the sync against the small copy of Business Central in the demo folder."""

import copy
import datetime as dt
import json
from types import SimpleNamespace

import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from demo.business_central import create_business_central
from demo.systems import DATA, SHOP_KEY, Running, create_shop
from order_sync.business_central import BusinessCentral, SignIn
from order_sync.database import Database
from order_sync.http import SystemUnavailable
from order_sync.sync import compare, fetch, send
from order_sync.systems import Shop

PRODUCTS = json.loads((DATA / "products.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def identity():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name, now = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")]), dt.datetime.now(dt.UTC)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(1).not_valid_before(now).not_valid_after(now + dt.timedelta(1))
                   .sign(key, hashes.SHA256()))
    encoding = serialization.Encoding
    pem = key.private_bytes(encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return SimpleNamespace(pem=pem, certificate=certificate, der=certificate.public_bytes(encoding.DER))


@pytest.fixture
def world(identity):
    app, waits = create_business_central(identity.certificate), []
    shop_app = create_shop()
    with Running(shop_app) as shop_url, Running(app) as url, Shop(shop_url, SHOP_KEY) as shop:
        sign_in = SignIn("tenant", "client", identity.pem, identity.der, login=url, sleep=waits.append)

        def connect(company="Chess", customer="WEB"):
            return BusinessCentral(company, customer, sign_in, url=f"{url}/api", sleep=waits.append)

        erp, database = connect(), Database(":memory:")
        erp.add_products(PRODUCTS)

        def run():
            return fetch(shop, database), dict(send(erp, database)), compare(erp, database)

        yield SimpleNamespace(state=app.state, erp=erp, database=database, run=run, connect=connect, waits=waits,
                              url=url, shop_orders=shop_app.state.orders)
        database.close()
        erp.close()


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
        world.erp.find(world.state.orders[0]["externalDocumentNumber"])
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
        BusinessCentral.from_folder("CRONUS NO", "C1", folder=tmp_path)


def status(world, number):
    row = world.database.order(number)
    return row["status"], row["reason"], row["erp_no"]


def change(world, number, **values):
    order = next(order for order in world.shop_orders if order["order_no"] == number)
    order.update(values, updated_at="2026-12-01T12:00:00+00:00")


def test_a_lost_order_that_is_changed_goes_to_a_person(world):
    """The last answer is lost, so the program does not know that the order arrived. Then it is changed."""
    world.state.failures.extend(["before", "before", "before", "after"] + ["before"] * 8)
    world.run()
    assert status(world, "W10001")[0] == "uncertain"
    lines = [{"sku": "BRETT-VINYL", "quantity": 1, "unit_price": "249.00"}]
    change(world, "W10001", customer_no="C999", lines=lines)
    assert world.run()[2] == [("W10001", 249.0, 249.0, "different customer")]
    assert status(world, "W10001") == (
        "review", "the ERP already has this order, but with a different customer, lines", "101001")


def test_a_lost_order_that_is_not_changed_is_found(world):
    world.state.failures.extend(["before", "before", "before", "after"] + ["before"] * 8)
    world.run()
    assert world.run() == (0, {"sent": 22, "refused": 1}, [])
    assert len(world.state.orders) == 22


def test_the_same_number_at_another_customer_is_another_order(world):
    world.state.orders.append({"externalDocumentNumber": "W10001", "customerNumber": "OTHER", "number": "999",
                               "totalAmountIncludingTax": 5, "salesOrderLines": []})
    assert world.run() == (24, {"sent": 22, "refused": 1}, [])
    assert status(world, "W10001") == ("sent", "", "101002")


def test_waits_as_long_as_business_central_asks(world):
    world.state.failures.extend(["busy", "busy"])
    assert world.run()[1] == {"sent": 22, "refused": 1}
    assert world.waits == [20, 20]


def test_stops_sending_when_business_central_is_still_busy(world):
    world.state.failures.extend(["busy"] * 4)
    assert world.run()[1] == {"waiting": 23, "stopped": 1}
    assert status(world, "W10001")[0] == "ready", "a system that is busy has not saved anything"


def test_an_answer_that_is_not_json_stops_the_run(world):
    world.state.failures.append("not json")
    with pytest.raises(requests.HTTPError):
        world.run()
    assert status(world, "W10001")[0] == "ready"


def test_apostrophes_do_not_break_the_filters(identity, world):
    change(world, "W10001", order_no="W'1' or number ne '")
    assert world.run()[1:] == ({"sent": 22, "refused": 1}, [])
    app = create_business_central(identity.certificate, company="King's Chess")
    with Running(app) as url:
        sign_in = SignIn("tenant", "client", identity.pem, identity.der, login=url)
        with BusinessCentral("King's Chess", "WEB", sign_in, url=f"{url}/api") as erp:
            assert erp.find("W'1") is None


def test_invoiced_orders_are_still_found(world):
    """A fully invoiced order is gone from the orders. This one is on two invoices, one for each line."""
    world.run()
    order = next(order for order in world.state.orders if len(order["salesOrderLines"]) == 2)
    world.state.orders.remove(order)
    for line in order["salesOrderLines"]:
        invoice = {key: value for key, value in order.items() if key != "salesOrderLines"}
        world.state.invoices.append(invoice | {
            "number": f"F{len(world.state.invoices)}", "orderNumber": order["number"], "salesInvoiceLines": [line],
            "totalAmountIncludingTax": line["quantity"] * line["unitPrice"]})
    assert world.run() == (0, {}, [])
    assert world.erp.find(order["externalDocumentNumber"]).erp_no == order["number"]


def test_an_order_that_is_partly_invoiced_is_counted_once(world):
    world.run()
    order = world.state.orders[0]
    world.state.invoices.append(copy.deepcopy(order) | {"number": "F1", "orderNumber": order["number"]})
    assert world.run() == (0, {}, [])


def test_a_token_that_is_withdrawn_is_replaced_once(world):
    world.state.token = "another"
    assert world.run()[1] == {"sent": 22, "refused": 1}
    assert world.state.sign_ins == 2


def test_a_lost_answer_for_a_product_is_found_again(world):
    del world.state.items["BRETT-TRE"], world.state.items["BRETT-VINYL"]
    world.state.item_failures.extend(["after", "before"])
    assert world.erp.add_products(PRODUCTS) == 2
    assert set(world.state.items) == set(PRODUCTS)


def test_the_certificate_can_be_text(identity, world):
    pem = identity.certificate.public_bytes(serialization.Encoding.PEM)
    with SignIn("tenant", "client", identity.pem, pem, login=world.url) as sign_in:
        assert BusinessCentral("Chess", "WEB", sign_in, url=f"{world.url}/api").find("W1") is None


@pytest.mark.parametrize("settings, key, certificate, problem", [
    ('{"tenant": "t"}', None, None, "must have both tenant and client"),
    ('{"tenant": "t", "client": "c"}', b"no", None, "key.pem is not a private key"),
    ('{"tenant": "t", "client": "c"}', None, b"no", "cert.cer is not a certificate")])
def test_wrong_key_files_are_explained(tmp_path, identity, settings, key, certificate, problem):
    (tmp_path / "config.json").write_text(settings, encoding="utf-8")
    (tmp_path / "key.pem").write_bytes(key or identity.pem)
    (tmp_path / "cert.cer").write_bytes(certificate or identity.der)
    with pytest.raises(ValueError, match=problem):
        BusinessCentral.from_folder("CRONUS NO", "C1", folder=tmp_path)


def test_another_environment_is_part_of_the_address(identity, monkeypatch):
    asked = []
    monkeypatch.setattr(BusinessCentral, "_get", lambda self, url, params: asked.append(url) or [{"id": "1"}])
    with SignIn("tenant", "client", identity.pem, identity.der) as sign_in:
        erp = BusinessCentral("Chess", "WEB", sign_in, environment="My Sandbox")
    assert asked[0].endswith("/v2.0/My%20Sandbox/api/v2.0/companies")
    assert "My Sandbox" in erp.identity


def test_an_order_is_uncertain_when_nothing_can_be_looked_up_after_a_lost_answer(world, monkeypatch):
    world.state.failures.append("after")
    find, looked = world.erp.find, []

    def find_once(number):
        looked.append(number)
        if len(looked) > 1:
            raise SystemUnavailable("down")
        return find(number)

    monkeypatch.setattr(world.erp, "find", find_once)
    world.run()
    assert status(world, "W10001")[0] == "uncertain"
    assert status(world, "W10002")[0] == "ready", "it was never sent"
    monkeypatch.undo()
    assert world.run() == (0, {"sent": 22, "refused": 1}, [])
    assert len(world.state.orders) == 22
