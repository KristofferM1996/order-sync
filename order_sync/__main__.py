import argparse
import json
import logging
import os
import sys
from pathlib import Path

import requests

from .database import REPORTS, Database
from .http import SystemUnavailable
from .sync import compare, fetch, send
from .systems import Erp, Shop


def table(columns, rows):
    text = [[("" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)) for value in row]
            for row in [columns, *rows]]
    widths = [max(map(len, column)) for column in zip(*text, strict=True)]
    return "\n".join("  ".join(value.ljust(width) for value, width in zip(row, widths, strict=True)).rstrip()
                     for row in text)


def print_report(database, name):
    columns, rows = database.report(name)
    print(f"\n{name.replace('_', ' ').capitalize()}\n{table(columns, rows) if rows else 'Nothing to show'}")


def run_sync(shop, erp, database):
    """Returns 0 when everything is in order, and 1 when something is left to do."""
    changed = fetch(shop, database)
    result = send(erp, database)
    differences = compare(erp, database)
    print(f"New or changed: {changed}. Sent: {result['sent']}. Refused: {result['refused']}. "
          f"Waiting: {result['waiting']}. Differences from the ERP: {len(differences)}.")
    return int(bool(result["waiting"] or differences or database.report("review")[1]))


def demo(database):
    from demo.systems import ERP_KEY, SHOP_KEY, Running, create_erp, create_shop

    shop_app, erp_app = create_shop(), create_erp()
    shop_app.state.failures.append(503)
    erp_app.state.failures.append("after")
    with Running(shop_app) as shop_url, Running(erp_app) as erp_url:
        shop, erp = Shop(shop_url, SHOP_KEY), Erp(erp_url, ERP_KEY)
        print("First run. The shop is down for a moment, and one answer from the ERP is lost:")
        run_sync(shop, erp, database)
        print("\nSecond run. Nothing is new, so nothing is sent again:")
        run_sync(shop, erp, database)
    for name in REPORTS:
        print_report(database, name)


def business_central(database, company, customer):
    """The made-up shop, but a real Business Central."""
    from demo.systems import DATA, SHOP_KEY, Running, create_shop

    from .business_central import BusinessCentral

    erp = BusinessCentral.from_folder(company, customer)
    added = erp.add_products(json.loads((DATA / "products.json").read_text(encoding="utf-8")))
    print(f"Signed in to {company}. Products added: {added}.")
    with Running(create_shop()) as shop_url:
        return run_sync(Shop(shop_url, SHOP_KEY), erp, database)


def main():
    parser = argparse.ArgumentParser(prog="order_sync", description="Move orders from a web shop to an ERP system")
    parser.add_argument("--db", type=Path, default=Path("output/orders.db"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="run everything against made-up systems, with an empty database")
    sync = commands.add_parser("sync", help="run once. Keys are read from SHOP_API_KEY and ERP_API_KEY")
    sync.add_argument("--shop-url", required=True)
    sync.add_argument("--erp-url", required=True)
    central = commands.add_parser("business-central", help="send the example orders to your own Business Central")
    central.add_argument("--company", required=True)
    central.add_argument("--customer", required=True, help="number of the customer that all web orders belong to")
    commands.add_parser("report", help="show one of the SQL reports").add_argument("name", choices=REPORTS)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s", stream=sys.stdout)

    if args.command == "demo":
        database = Database(":memory:")
        demo(database)
        return 0
    if args.command == "sync":
        missing = [name for name in ("SHOP_API_KEY", "ERP_API_KEY") if not os.environ.get(name)]
        if missing:
            parser.error(f"set {' and '.join(missing)} first")
    args.db.parent.mkdir(parents=True, exist_ok=True)
    database = Database(args.db)
    try:
        if args.command == "report":
            print_report(database, args.name)
            return 0
        if args.command == "business-central":
            return business_central(database, args.company, args.customer)
        shop = Shop(args.shop_url.rstrip("/"), os.environ["SHOP_API_KEY"])
        erp = Erp(args.erp_url.rstrip("/"), os.environ["ERP_API_KEY"])
        return run_sync(shop, erp, database)
    except (SystemUnavailable, requests.HTTPError) as error:
        print(f"Stopped: {error}. Run it again later. It continues where it stopped.")
        return 2
    except ValueError as error:
        print(f"Stopped: {error}. A person must look at this.")
        return 2
    finally:
        database.close()


if __name__ == "__main__":
    sys.exit(main())
