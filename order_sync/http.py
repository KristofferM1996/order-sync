"""One way to call both systems: with a time limit, and new attempts when it is safe."""

import logging
import random
import time
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import requests

ATTEMPTS = 4
TIMEOUT = 10
LONGEST_WAIT = 60
log = logging.getLogger("order_sync")


class SystemUnavailable(Exception):
    """The system did not answer properly, even after new attempts.

    maybe_saved: it may have saved what we sent, even if we got no proper answer.
    asked_to_wait: it asked for a pause, so nothing more should be sent in this run.
    """

    def __init__(self, message, maybe_saved=False, asked_to_wait=False):
        super().__init__(message)
        self.maybe_saved, self.asked_to_wait = maybe_saved, asked_to_wait


class Client:
    """A connection to one system. Use it in a with statement, so it is always closed."""

    def __init__(self, **options):
        self.options = options
        self.session = requests.Session()

    def close(self):
        self.session.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def pause(seconds):
    """Waits a little longer than asked, so many programs do not come back at the same moment."""
    time.sleep(seconds * random.uniform(1, 1.25))


def retry_after(response):
    """The number of seconds the system asks us to wait, or None. The header is a number or a date."""
    text = response.headers.get("Retry-After", "").strip()
    if text.isascii() and text.isdigit():
        return int(text)
    try:
        time_ = parsedate_to_datetime(text)
    except ValueError:
        return None
    if time_.tzinfo is None:
        time_ = time_.replace(tzinfo=UTC)
    return max(0, round((time_ - datetime.now(UTC)).total_seconds()))


def call(session, method, url, sleep=pause, attempts=ATTEMPTS, before_retry=None, **kwargs):
    """Tries again after a lost connection, 429 or 5xx. Other answers are returned to the caller.

    before_retry runs before every new attempt. If it returns something, that is the answer, and nothing is sent.
    """
    if attempts < 1:
        raise ValueError("there must be at least one attempt")
    kwargs.setdefault("timeout", TIMEOUT)
    place, maybe_saved, saves = url.split("?")[0], False, method != "GET"
    for attempt in range(1, attempts + 1):
        asked = None
        try:
            response = session.request(method, url, **kwargs)
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as error:
            problem = type(error).__name__
            maybe_saved |= saves and not isinstance(error, requests.ConnectTimeout)
        else:
            if response.status_code != 429 and response.status_code < 500:
                return response
            problem = f"status {response.status_code}"
            maybe_saved |= saves and response.status_code != 429
            asked = retry_after(response)
        log.warning("%s %s, attempt %s: %s", method, place, attempt, problem)
        if attempt == attempts or (asked or 0) > LONGEST_WAIT:
            break
        sleep(2 ** (attempt - 1) if asked is None else asked)
        if before_retry:
            try:
                found = before_retry()
            except SystemUnavailable as error:
                error.maybe_saved = maybe_saved
                raise
            if found:
                return found
    raise SystemUnavailable(f"{place}: {problem}", maybe_saved, asked is not None)
