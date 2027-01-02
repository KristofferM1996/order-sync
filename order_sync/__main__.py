import argparse
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path

import requests

from .business_central import BusinessCentral
from .database import REPORTS, AlreadyRunning, Database, only_one_run
from .http import SystemUnavailable
from .sync import run
from .systems import Erp, Shop

XML_DATABASE, CENTRAL_DATABASE = Path("output/orders.db"), Path("output/bc.db")


def table(columns, rows):
    text = [[("" if value is None else f"{value:.2f}" if isinstance(value, float) else str(value)) for value in row]
            for row in [columns, *rows]]
    widths = [max(map(len, column)) for column in zip(*text, strict=True)]
    return "\n".join("  ".join(value.ljust(width) for value, width in zip(row, widths, strict=True)).rstrip()
                     for row in text)


def print_table(title, columns, rows):
    print(f"\n{title}\n{table(columns, rows) if rows else 'Nothing to show'}")


def print_report(database, name):
    print_table(name.replace("_", " ").capitalize(), *database.report(name))


def run_sync(shop, erp, database):
    """Returns 0 when everything is in order, 1 when something is left to do, and 2 when a system was down."""
    database.belongs_to(erp.identity)
    result = run(shop, erp, database)
    changed = "not fetched" if result.changed is None else result.changed
    different = "not checked" if result.differences is None else result.differences
    print(f"New or changed: {changed}. Sent: {result.sent}. Refused: {result.refused}. Waiting: {result.waiting}. "
          f"For a person: {result.review}. Differences from the ERP: {different}.", flush=True)
    if result.system_was_down:
        print("A system did not answer. Run it again later. It continues where it stopped.")
        return 2
    return int(bool(result.waiting or result.differences or result.review))


def demo():
    from demo.systems import ERP_KEY, SHOP_KEY, Running, create_erp, create_shop

    shop_app, erp_app = create_shop(), create_erp()
    shop_app.state.failures.append(503)
    erp_app.state.failures.append("after")
    with (Database(":memory:") as database, Running(shop_app) as shop_url, Running(erp_app) as erp_url,
          Shop(shop_url, SHOP_KEY) as shop, Erp(erp_url, ERP_KEY) as erp):
        print("First run. The shop is down for a moment, and one answer from the ERP is lost:", flush=True)
        run_sync(shop, erp, database)
        print("\nSecond run. Nothing is new, so nothing is sent again:", flush=True)
        run_sync(shop, erp, database)
        for name in REPORTS:
            print_report(database, name)


def business_central(database, args):
    """The made-up shop, but a real Business Central."""
    from demo.systems import DATA, SHOP_KEY, Running, create_shop

    with BusinessCentral.from_folder(args.company, args.customer, args.environment) as erp:
        database.belongs_to(erp.identity)
        added = erp.add_products(json.loads((DATA / "products.json").read_text(encoding="utf-8")))
        print(f"Signed in to {args.company}. Products added: {added}.", flush=True)
        with Running(create_shop()) as shop_url, Shop(shop_url, SHOP_KEY) as shop:
            return run_sync(shop, erp, database)


def read_arguments(words):
    parser = argparse.ArgumentParser(prog="order_sync", description="Move orders from a web shop to an ERP system")
    parser.add_argument("--db", type=Path, help=f"the database. Normally {XML_DATABASE.as_posix()}, "
                                                f"and {CENTRAL_DATABASE.as_posix()} for business-central")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="run everything against made-up systems, with an empty database")
    sync = commands.add_parser("sync", help="run once. Keys are read from SHOP_API_KEY and ERP_API_KEY")
    sync.add_argument("--shop-url", required=True)
    sync.add_argument("--erp-url", required=True)
    central = commands.add_parser("business-central", help="send the example orders to your own Business Central")
    central.add_argument("--company", required=True)
    central.add_argument("--customer", required=True, help="number of the customer that all web orders belong to")
    central.add_argument("--environment", default="production", help="for example Sandbox. Normally production")
    commands.add_parser("report", help="show one of the SQL reports").add_argument("name", choices=REPORTS)
    for name, text in {"history": "show everything that has happened to an order",
                       "approve": "you have looked at the order, and it is fine as it is in the ERP, or not to be sent",
                       "retry": "send an order again after the ERP refused it"}.items():
        commands.add_parser(name, help=text).add_argument("order_no")
    args = parser.parse_args(words)
    if args.command == "sync":
        if missing := [name for name in ("SHOP_API_KEY", "ERP_API_KEY") if not os.environ.get(name)]:
            parser.error(f"set {' and '.join(missing)} first")
    args.db = args.db or (CENTRAL_DATABASE if args.command == "business-central" else XML_DATABASE)
    if args.command in ("report", "history", "approve", "retry") and not args.db.is_file():
        parser.error(f"there is no database at {args.db}. Choose one with --db before the command")
    return args


def execute(args):
    if args.command == "demo":
        demo()
        return 0
    if args.command in ("report", "history"):
        with Database(args.db) as database:
            if args.command == "report":
                print_report(database, args.name)
            else:
                print_table(f"Order {args.order_no}", *database.history(args.order_no))
        return 0
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with only_one_run(args.db), Database(args.db) as database:
        if args.command == "business-central":
            return business_central(database, args)
        if args.command == "sync":
            with (Shop(args.shop_url.rstrip("/"), os.environ["SHOP_API_KEY"]) as shop,
                  Erp(args.erp_url.rstrip("/"), os.environ["ERP_API_KEY"]) as erp):
                return run_sync(shop, erp, database)
        result = database.approve(args.order_no) if args.command == "approve" else database.retry(args.order_no)
        print(f"Order {args.order_no}: {result}.")
        return 0


def main(words=None):
    args = read_arguments(words)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")  # to stderr
    try:
        return execute(args)
    except SystemUnavailable as error:
        problem = f"{error}. Run it again later. It continues where it stopped."
    except requests.HTTPError as error:
        problem = f"{error}. Trying again will not help. Check the address, the key and the permissions."
    except ModuleNotFoundError as error:
        problem = f'{error}. The made-up shop needs more packages. Run this in the repository: pip install -e ".[demo]"'
    except AlreadyRunning as error:
        problem = f"{error}. Wait until it is finished."
    except (ValueError, sqlite3.Error) as error:
        problem = f"{error}. A person must look at this."
    print(f"Stopped: {problem}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
