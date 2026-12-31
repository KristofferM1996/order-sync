"""Makes the example orders. Everything is made up. Run again only if you want to change them."""

import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

PRODUCTS = {"KAFFE-500": 119, "KOPP-HVIT": 89, "TE-GRONN": 79, "KVERN-01": 649, "FILTER-100": 39,
            "TERMOS-1L": 349, "KANNE-06": 299, "SKJE-MAL": 49}
rng = random.Random(7)
start = datetime(2026, 11, 2, 8, tzinfo=UTC)
orders = []
for number in range(24):
    time = start + timedelta(hours=7 * number, minutes=rng.randrange(60))
    lines = [{"sku": sku, "quantity": rng.randint(1, 4), "unit_price": f"{PRODUCTS[sku]}.00"}
             for sku in rng.sample(list(PRODUCTS), rng.randint(1, 3))]
    total = sum(line["quantity"] * PRODUCTS[line["sku"]] for line in lines)
    orders.append({"order_no": f"W{10001 + number}", "customer_no": f"C{rng.randint(200, 260)}",
                   "ordered_at": time.isoformat(), "updated_at": (time + timedelta(minutes=5)).isoformat(),
                   "currency": "NOK", "lines": lines, "total": f"{total}.00"})
# Two orders that need a person: a total that does not add up, and a product the ERP does not have.
orders[9]["total"] = f"{int(orders[9]['total'][:-3]) + 100}.00"
orders[17]["lines"][0]["sku"] = "KOPP-ROSA"

folder = Path(__file__).parent
(folder / "orders.json").write_text(json.dumps(orders, indent=1) + "\n", encoding="utf-8")
(folder / "products.json").write_text(json.dumps(list(PRODUCTS), indent=1) + "\n", encoding="utf-8")
