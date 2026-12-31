"""One way to call both systems: with a time limit, and new attempts when it is safe."""

import logging
import time

import requests

ATTEMPTS = 4
TIMEOUT = 10
LONGEST_WAIT = 30
log = logging.getLogger("order_sync")


class SystemUnavailable(Exception):
    """The system did not answer properly, even after new attempts."""


def call(session, method, url, sleep=time.sleep, attempts=ATTEMPTS, **kwargs):
    """Tries again after a lost connection, 429 or 5xx. Other answers are returned to the caller."""
    for attempt in range(1, attempts + 1):
        wait = 2 ** (attempt - 1)
        try:
            response = session.request(method, url, timeout=TIMEOUT, **kwargs)
        except (requests.ConnectionError, requests.Timeout) as error:
            problem = type(error).__name__
        else:
            if response.status_code != 429 and response.status_code < 500:
                return response
            problem = f"status {response.status_code}"
            asked = response.headers.get("Retry-After", "")
            if asked.isdigit():
                wait = min(int(asked), LONGEST_WAIT)
        log.warning("%s %s, attempt %s: %s", method, url.split("?")[0], attempt, problem)
        if attempt < attempts:
            sleep(wait)
    raise SystemUnavailable(f"{url.split('?')[0]}: {problem}")
