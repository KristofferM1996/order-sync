"""The demo page must show what the program really does."""

import json

from demo.record import FILE, text


def test_the_recordings_match_the_program():
    saved = FILE.read_text(encoding="utf-8")
    assert saved == text(), "run python -m demo.record again"

    scenarios = json.loads(saved.split("window.RECORDED = ")[1].rstrip(";\n"))["scenarios"]
    numbers = {name: [len(run["erp"]) for run in runs] for name, runs in scenarios.items()}
    assert numbers["fine"] == numbers["lost"] == numbers["changed"] == [22, 22]
    assert numbers["down"] == [6, 22]
    assert numbers["unchecked"] == [23, 23], "without looking first, one order is there twice"
    assert "more than one order with the number W10007" in scenarios["unchecked"][0]["stopped"]
    assert scenarios["changed"][1]["orders"]["W10003"][:2] == [
        "review", "the order was changed in the shop after it was sent"]
