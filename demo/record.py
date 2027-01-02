"""Records what the program does when something goes wrong, for the demo page: python -m demo.record

The page only plays these recordings. A test checks that they still match the program.
"""

import json
import re
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import requests

from order_sync import sync
from order_sync.business_central import BusinessCentral
from order_sync.database import Database
from order_sync.systems import Shop

from .business_central import create_business_central
from .systems import DATA, SHOP_KEY, Running, create_shop

FILE = Path(__file__).parent.parent / "site" / "runs.js"
OK = [""] * 6  # six orders go well before the trouble starts
SCENARIOS = {
    "fine": [],
    "lost": [*OK, "after"],
    "unchecked": [*OK, "after"],
    "down": [*OK, *["before"] * 12],  # three orders, with four attempts each
    "changed": [],
}


def signed_in(request):
    request.headers["Authorization"] = "Bearer good"
    return request


def describe(method, url, options, response):
    """One HTTP call as the page needs it."""
    path = urlsplit(url)
    step = {"status": response.status_code}
    if path.path == "/orders":
        return {"do": "fetch", "orders": [o["order_no"] for o in response.json()["orders"]], **step}
    if method == "POST":
        answer = response.json()
        return {"do": "send", "order": options["json"]["externalDocumentNumber"], **step,
                **({"number": answer["number"]} if "number" in answer else {})}
    query = (options.get("params") or parse_qs(path.query)).get("$filter", "")
    query = query[0] if isinstance(query, list) else query
    if path.path.endswith("/salesInvoices"):
        return None  # asked together with the orders, and nothing is invoiced here
    if wanted := re.search(r"externalDocumentNumber eq '(.*)'", query):
        return {"do": "look", "order": wanted[1], "found": len(response.json()["value"]), **step}
    return {"do": "compare", **step}


def run(shop, erp, database, central):
    steps, request = [], requests.Session.request

    def recorded(session, method, url, **options):
        response = request(session, method, url, **options)
        step = describe(method, url, options, response)
        if step and (step["do"] != "compare" or steps[-1:] != [step]):  # one step, even if the answer has many pages
            steps.append(step)
        return response

    erp.options = {"sleep": lambda seconds: steps.append({"do": "wait", "seconds": seconds})}
    with patch.object(requests.Session, "request", recorded):
        try:
            result, stopped = sync.run(shop, erp, database), ""
        except ValueError as error:
            result, stopped = None, str(error)
    rows = database.connection.execute("SELECT order_no, status, reason, erp_no FROM orders ORDER BY order_no")
    return {
        "steps": steps, "summary": asdict(result) if result else None, "stopped": stopped,
        "orders": {row["order_no"]: [row["status"], row["reason"], row["erp_no"]] for row in rows},
        "erp": [[order["externalDocumentNumber"], order["number"]] for order in central.state.orders],
    }


def record(name):
    """Two runs after each other, with an empty database at the start."""
    shop_app, central = create_shop(), create_business_central()
    with (Database(":memory:") as database, Running(shop_app) as shop_url, Running(central) as url,
          Shop(shop_url, SHOP_KEY) as shop, BusinessCentral("Chess", "WEB", signed_in, url=f"{url}/api") as erp):
        erp.add_products(json.loads((DATA / "products.json").read_text(encoding="utf-8")))
        central.state.failures.extend(SCENARIOS[name])
        if name == "unchecked":
            erp.find = lambda number: None  # the mistake this program is made to avoid
        runs = [run(shop, erp, database, central)]
        if name == "changed":
            order = next(order for order in shop_app.state.orders if order["order_no"] == "W10003")
            order["lines"][0]["quantity"] += 1
            added = sum(line["quantity"] * Decimal(line["unit_price"]) for line in order["lines"])
            order.update(total=f"{added:.2f}", updated_at="2026-12-01T12:00:00+00:00")
        runs.append(run(shop, erp, database, central))
        if name == "changed":
            runs[1]["changed_order"] = order
    return runs


def text():
    orders = json.loads((DATA / "orders.json").read_text(encoding="utf-8"))
    products = json.loads((DATA / "products.json").read_text(encoding="utf-8"))
    data = {"orders": orders, "products": products, "scenarios": {name: record(name) for name in SCENARIOS}}
    recorded = json.dumps(data, ensure_ascii=False)
    return f"// Made by python -m demo.record. Do not edit.\nwindow.RECORDED = {recorded};\n"


if __name__ == "__main__":
    FILE.write_text(text(), encoding="utf-8", newline="\n")
    print(f"Saved {FILE.name}")
