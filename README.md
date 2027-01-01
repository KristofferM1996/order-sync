# Order Sync

[![Tests](https://github.com/KristofferM1996/order-sync/actions/workflows/tests.yml/badge.svg)](https://github.com/KristofferM1996/order-sync/actions/workflows/tests.yml)

**Moves orders from a web shop to Microsoft Dynamics 365 Business Central, without making two orders when an answer is lost.**

## [Try to break it in your browser](https://kristofferm1996.github.io/order-sync/)

Choose what goes wrong: a lost answer, a system that goes down or a customer who changes an order. Then follow the 24 orders. You can also turn off the safety check, and see one order arrive twice.

![Sales orders from the chess shop in Business Central, with the web shop's order number in its own column](docs/business-central.png)

The shop sells chess equipment and is made up. Business Central is real: a trial version with Microsoft's demo company. Here is what happened with 24 example orders:

| Result | Orders |
|---|---:|
| Arrived, and the total calculated by Business Central matches | 22 |
| Stopped, because the lines did not add up to the total | 1 |
| Refused by Business Central, because the product does not exist | 1 |

The last two have mistakes on purpose. Running it again sent nothing.

`Python` · `SQL` · `REST API` · `JSON` · `XML` · `Dynamics 365 Business Central` · `Microsoft Entra ID` · `GitHub Actions`

```mermaid
flowchart LR
    shop[Web shop<br>made up] -->|1. fetch new and changed orders| db[(SQL database)]
    db -->|2. send checked orders| erp[Business Central]
    erp -->|3. compare| db
    db --> person[Unclear orders<br>go to a person]
```

## The problem

Moving data from one system to another is easy when everything works. The hard part is what happens when it does not. If the ERP saves an order but the answer is lost, should the order be sent again? If the program stops halfway, where does it continue? And how do you know that both systems have the same orders?

**Business Central does not stop duplicates.** I sent it the same order number twice, and got two orders. So the program looks for the order before every attempt. In a run against the real system, I threw away the answer to one order. The program found the order and did not make a second one.

## Try it

You do not need any accounts. The program can also send to a small ERP that runs on your own PC and takes XML.

You need Python 3.12 or newer.

```
git clone https://github.com/KristofferM1996/order-sync.git
cd order-sync
python -m pip install -r requirements.txt
python -m order_sync demo
```

The demo makes the shop fail once and loses one answer from the ERP. Every order still arrives exactly once:

```
First run. The shop is down for a moment, and one answer from the ERP is lost:
WARNING GET http://127.0.0.1:50691/orders, attempt 1: status 503
WARNING POST http://127.0.0.1:50694/sales-orders, attempt 1: status 500
WARNING Order W10018 was refused: unknown product BRETT-GLASS
New or changed: 24. Sent: 22. Refused: 1. Waiting: 0. Differences from the ERP: 0.

Second run. Nothing is new, so nothing is sent again:
New or changed: 0. Sent: 0. Refused: 0. Waiting: 0. Differences from the ERP: 0.

Review
order_no  customer_no  ordered_at                 reason
W10010    C207         2026-11-04T23:19:00+00:00  the lines add up to 2722.00, but the total is 2822.00
W10018    C235         2026-11-07T07:58:00+00:00  refused by the ERP: unknown product BRETT-GLASS
```

Two of the 24 example orders have mistakes on purpose, to show where they end up.

To run the two systems and the sync separately, start `python -m demo` in one window. It prints the addresses and keys. In another window, set `SHOP_API_KEY` and `ERP_API_KEY`, and run:

```
python -m order_sync sync --shop-url http://127.0.0.1:8001 --erp-url http://127.0.0.1:8002
python -m order_sync report daily_sales
```

### With your own Business Central

1. Register an app in Microsoft Entra ID with the application permission `API.ReadWrite.All` for Business Central, and upload a certificate.
2. Add the app on the page **Microsoft Entra Applications** in Business Central, with the permission set `D365 BUS FULL ACCESS`.
3. Make one customer that all the web orders belong to.
4. Put `config.json` (`{"tenant": "...", "client": "..."}`), `key.pem` and `cert.cer` in a folder named `.order-sync` in your home folder.

```
python -m order_sync --db output/bc.db business-central --company "CRONUS NO" --customer C00010
```

It adds the eight example products and then the orders. The product settings fit the Norwegian demo company.

## Choices worth explaining

- **The program signs in as itself, with a certificate.** No person's password is used, and there is no shared secret to leak. The private key never leaves the PC.
- **An order and its lines are sent in one call.** If one product is unknown, Business Central saves nothing, so there are no half orders.
- **Only problems with the order itself send it to a person.** A missing permission stops the whole run, so 22 good orders are not blamed for it.
- **A page of orders and the time of the last change are saved in one transaction.** After a crash, the next run continues from the right place.
- **Only temporary errors are tried again:** a lost connection, "too many requests" and server errors. The program waits longer each time, or as long as the system asks. A wrong key stops it at once.
- **After three failures in a row it stops sending.** The remaining orders wait for the next run.
- **An order that is changed after it was sent goes to a person.** The program does not guess whether the ERP should be corrected.
- **Amounts are stored as whole øre.** `0.29 * 100` is 28.999… in ordinary decimals, and that is how totals end up one øre wrong.
- **The two systems are compared after every run.** "No errors" is not proof that they match.

## The SQL

The queries are in [`order_sync/sql`](order_sync/sql), one file for each report:

| Report | What it shows | SQL used |
|---|---|---|
| `differences` | Orders where the database and the ERP disagree | `FULL OUTER JOIN`, `CASE` |
| `daily_sales` | Sales per day with a running total | `WITH`, window function |
| `top_products` | Products with the highest sales | `JOIN`, `RANK` |
| `review` | Orders a person must look at | |
| `status` | Number of orders and value in each status | `GROUP BY` |

## Tests

```
python -m pip install -r requirements-dev.txt
python -m ruff check .
python -m pytest
```

There are 38 tests. Most of them run the whole flow over HTTP, with pages, errors, lost answers and changed orders. The tests use [a small copy of Business Central](demo/business_central.py) that follows the rules I saw in the real one. The web page plays recordings of the program, made with `python -m demo.record`, and a test fails if they no longer match. GitHub Actions runs them on Windows and Linux.

## Limits

- It is tried with a trial version and example orders, not in a real business.
- If Business Central is slow and saves an order after the program has looked for it, there could still be two. The comparison would stop and say so.
- The orders are not shipped or invoiced.
- It runs once each time it is started. A scheduler must start it again, and only one run at a time.
- SQLite fits one program on one PC. Several at once would need a database server.
- Deleted orders and refunds are not handled.

The code was written with AI coding agents. [MIT licence](LICENSE).
