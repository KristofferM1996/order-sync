"""New attempts, and how long to wait before them."""

import socket
import threading
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import pytest
import requests

from order_sync.http import SystemUnavailable, call


class Answers:
    """Gives one answer after the other: a status, (status, Retry-After) or an error."""

    def __init__(self, *answers):
        self.answers, self.options = list(answers), []

    def request(self, method, url, **options):
        self.options.append(options)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        response = requests.Response()
        response.status_code, wait = answer if isinstance(answer, tuple) else (answer, None)
        if wait is not None:
            response.headers["Retry-After"] = wait
        return response


def waits(*answers, **options):
    waited = []
    call(Answers(*answers), "POST", "http://x", sleep=waited.append, **options)
    return waited


def test_waits_longer_each_time():
    assert waits(500, requests.Timeout(), requests.exceptions.ChunkedEncodingError(), 200) == [1, 2, 4]


def test_waits_as_long_as_asked():
    assert waits((429, "7"), (503, " 60 "), 200) == [7, 60]
    assert waits((429, "soon"), 200) == [1]
    at = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    assert waits((429, at), 200)[0] == pytest.approx(30, abs=2)
    assert waits((429, "Mon, 01 Jan 2024 00:00:00 GMT"), 200) == [0]


def test_gives_up_instead_of_coming_back_too_early():
    session = Answers((429, "3600"), 200)
    with pytest.raises(SystemUnavailable) as stopped:
        call(session, "GET", "http://x", sleep=pytest.fail)
    assert stopped.value.asked_to_wait and len(session.options) == 1


@pytest.mark.parametrize("method, answer, maybe", [
    ("POST", 500, True), ("POST", requests.ConnectionError(), True), ("POST", 429, False),
    ("POST", requests.ConnectTimeout(), False), ("GET", 500, False)])
def test_knows_if_something_may_have_been_saved(method, answer, maybe):
    with pytest.raises(SystemUnavailable) as stopped:
        call(Answers(answer), method, "http://x", attempts=1)
    assert stopped.value.maybe_saved == maybe


def test_what_is_found_before_a_new_attempt_is_the_answer():
    session = Answers(500, 200)
    assert call(session, "POST", "http://x", sleep=lambda _: None, before_retry=lambda: "found") == "found"
    assert len(session.options) == 1


def test_the_time_limit_can_be_changed():
    session = Answers(200, 200)
    call(session, "GET", "http://x")
    call(session, "GET", "http://x", timeout=3)
    assert [options["timeout"] for options in session.options] == [10, 3]
    with pytest.raises(ValueError):
        call(session, "GET", "http://x", attempts=0)


def test_a_connection_that_is_lost_in_the_middle_of_an_answer_is_tried_again():
    answers = [b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\nhalf",
               b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\nfull"]
    with socket.create_server(("127.0.0.1", 0)) as server, requests.Session() as session:
        def serve():
            for answer in answers:
                connection, _ = server.accept()
                with connection:
                    connection.recv(9999)
                    connection.sendall(answer)

        threading.Thread(target=serve, daemon=True).start()
        url = f"http://127.0.0.1:{server.getsockname()[1]}"
        assert call(session, "GET", url, sleep=lambda _: None).text == "full"
