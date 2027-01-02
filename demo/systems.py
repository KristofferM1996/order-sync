"""A made-up web shop and a made-up ERP system, so the program can be tried without any accounts."""

import json
import threading
import xml.etree.ElementTree as ET
from collections import deque
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Header, HTTPException, Request, Response

DATA = Path(__file__).parent.parent / "data"
SHOP_KEY, ERP_KEY = "demo-shop-key", "demo-erp-key"


def place(order):
    """Sorted by the real time, because 10:00+02:00 is earlier than 09:00+00:00."""
    return datetime.fromisoformat(order["updated_at"]).astimezone(UTC), order["order_no"]


def read_place(cursor):
    time, _, number = cursor.partition("|")
    return datetime.fromisoformat(time).astimezone(UTC), number


def create_shop(orders=None, page_size=10):
    app = FastAPI(title="Demo shop")
    app.state.orders = orders if orders is not None else json.loads((DATA / "orders.json").read_text(encoding="utf-8"))
    app.state.failures = deque()  # status codes to answer with before the shop works again

    @app.get("/orders")
    def list_orders(updated_since: str = "", cursor: str = "", authorization: str = Header("")):
        if authorization != f"Bearer {SHOP_KEY}":
            raise HTTPException(401)
        if app.state.failures:
            raise HTTPException(app.state.failures.popleft(), headers={"Retry-After": "1"})
        start = read_place(cursor or updated_since or "1970-01-01T00:00:00+00:00")
        found = sorted((o for o in app.state.orders if place(o) > start), key=place)
        page = found[:page_size]
        if len(found) <= page_size:
            return {"orders": page, "next_cursor": None}
        time, number = place(page[-1])
        return {"orders": page, "next_cursor": f"{time.isoformat()}|{number}"}

    return app


def create_erp():
    app = FastAPI(title="Demo ERP")
    app.state.products = set(json.loads((DATA / "products.json").read_text(encoding="utf-8")))
    app.state.saved = {}
    app.state.failures = deque()  # "before" fails without saving, "after" saves and then loses the answer

    def xml(status, element):
        body = ET.tostring(element, encoding="utf-8", xml_declaration=True)
        return Response(body, status, media_type="application/xml")

    def error(status, message):
        root = ET.Element("Error")
        ET.SubElement(root, "Message").text = message
        return xml(status, root)

    def saved_order(order):
        """The order as it was received, with the ERP's own number and total."""
        root = ET.fromstring(order["body"])
        root.set("erpNumber", order["erp_no"])
        root.find("Total").text = order["total"]
        return root

    def check_key(key):
        if key != ERP_KEY:
            raise HTTPException(401)

    @app.post("/sales-orders")
    async def receive(request: Request, x_api_key: str = Header("")):
        check_key(x_api_key)
        failure = app.state.failures.popleft() if app.state.failures else ""
        if failure == "before":
            raise HTTPException(503)
        body = await request.body()
        order = ET.fromstring(body)
        number = order.attrib["number"]
        known = app.state.saved.get(number)
        if known and known["body"] != body:
            return error(409, f"order {number} already exists with other content")
        for line in order.iter("Line"):
            if line.attrib["sku"] not in app.state.products:
                return error(422, f"unknown product {line.attrib['sku']}")
        if not known:
            total = sum(int(line.attrib["quantity"]) * Decimal(line.text) for line in order.iter("Line"))
            known = {"body": body, "erp_no": f"SO-{len(app.state.saved) + 5001}", "total": str(total)}
            app.state.saved[number] = known
        if failure == "after":
            raise HTTPException(500)
        return xml(200, ET.Element("Receipt", number=number, erpNumber=known["erp_no"]))

    @app.get("/sales-orders")
    def list_orders(x_api_key: str = Header("")):
        check_key(x_api_key)
        root = ET.Element("SalesOrders")
        root.extend(saved_order(order) for order in app.state.saved.values())
        return xml(200, root)

    @app.get("/sales-orders/{number:path}")
    def one_order(number: str, x_api_key: str = Header("")):
        check_key(x_api_key)
        if number not in app.state.saved:
            return error(404, f"there is no order {number}")
        return xml(200, saved_order(app.state.saved[number]))

    return app


class Running:
    """Runs an app on a free port in the background: with Running(create_shop()) as url: ..."""

    def __init__(self, app, port=0):
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("the demo system did not start")
            self.thread.join(0.01)
        return f"http://127.0.0.1:{self.server.servers[0].sockets[0].getsockname()[1]}"

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(5)
