"""Runs both made-up systems until you press Ctrl+C. Open /docs on the shop to see its API."""

import time

from .systems import ERP_KEY, SHOP_KEY, Running, create_erp, create_shop

with Running(create_shop(), 8001) as shop, Running(create_erp(), 8002) as erp:
    print(f"Shop: {shop}/docs (key: {SHOP_KEY})\nERP:  {erp}/docs (key: {ERP_KEY})\nPress Ctrl+C to stop.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
