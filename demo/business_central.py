"""Business Central's rules, as seen in the real system, in a small copy that runs on this PC."""

import base64
import re
from collections import deque
from urllib.parse import parse_qs

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


def create_business_central(public_key=None):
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
