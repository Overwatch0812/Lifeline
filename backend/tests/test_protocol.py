"""The mesh line format shared with the phones (Protocol.kt)."""
import pytest

import protocol


def test_parses_a_report():
    m = protocol.parse("M|B313-7|5|1700000000|52.52,13.405|Fire in building 4")
    assert (m.type, m.id, m.hops, m.origin_phone) == ("M", "B313-7", 5, "B313")
    r = protocol.as_report(m)
    assert (r.phone, r.sent_at, r.lat, r.lon, r.text) == ("B313", 1700000000, 52.52, 13.405, "Fire in building 4")


def test_parses_ack_and_heartbeat():
    assert protocol.parse("A|17B9-3|4|CP-2|17B9|1700000000").fields[:2] == ["CP-2", "17B9"]
    assert protocol.parse("H|17B9-4|5|17B9|1700000000|93|1").fields == ["17B9", "1700000000", "93", "1"]


def test_report_without_location_keeps_text():
    r = protocol.as_report(protocol.parse("M|B313-8|5|1700000000|nope|Need water"))
    assert r.lat is None and r.lon is None and r.text == "Need water"


@pytest.mark.parametrize("line", [
    "",                                   # empty
    "garbage",                            # no fields
    "X|B313-1|5|a|b|c",                   # unknown type
    "M|B313-1|five|1|2,3|text",           # hops not a number
    "M|B313-1|11|1|2,3|text",             # hops out of range
    "M||5|1|2,3|text",                    # empty id
    "M|B313-1|5|1700000000",              # report missing fields
    "H|B313-1|5|B313|1700000000|90",      # heartbeat missing peers
    "M|B313-1|5|1|2,3|" + "x" * 2000,     # too long
])
def test_rejects_bad_lines(line):
    with pytest.raises(protocol.BadLine):
        protocol.parse(line)


def test_clean_removes_field_separator_and_extra_space():
    assert protocol.clean("Leave  | now\n please") == "Leave / now please"
    assert len(protocol.clean("a" * 500)) == 200


def test_warning_line_is_a_valid_mesh_line():
    w = protocol.Warning(id="CP-1", hazard="FIRE", action="Leave | building 4", severity="critical",
                         lat=52.52, lon=13.405, radius_m=500, issued_at=1700000000)
    m = protocol.parse(w.line())
    assert m.type == "W" and m.id == "CP-1" and m.hops == protocol.START_HOPS
    assert "Leave / building 4" in m.fields and m.fields[-1] == "UNSIGNED"
    # the signed part leaves out hops, so a relayed copy stays valid once signing exists
    assert "|5|" not in w.signed_part()
