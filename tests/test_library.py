import pytest

from changepilot.library import (
    is_multi_element_device,
    parse_value,
    rank_value_candidates,
    same_value,
    select_value_candidate,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10kΩ", (10000.0, "Ω")),
        ("4.7k", (4700.0, "Ω")),
        ("100nF", (1e-7, "F")),
        ("0.1uF", (1e-7, "F")),
        ("1mH", (1e-3, "H")),
    ],
)
def test_parse_value(text, expected):
    got = parse_value(text)
    assert got is not None
    assert got[0] == pytest.approx(expected[0])
    assert got[1] == expected[1]


def test_same_value_equivalent_units():
    assert same_value("4.7kΩ", "4700Ω")
    assert same_value("100nF", "0.1uF")
    assert not same_value("10kΩ", "4.7kΩ")


def test_same_value_non_numeric_literal():
    assert same_value("GREEN", "green")
    assert same_value("NE555DR", "NE555DR")
    assert not same_value("NE555DR", "NE555P")


def _cap(name, footprint, supplier):
    return {
        "name": name,
        "footprint_name": footprint,
        "other_property": {"Value": "100nF"},
        "supplier_id": supplier,
        "manufacturer_id": name,
        "symbol_uuid": f"sym-{name}",
    }


def test_rank_value_candidates_can_exclude_cap_arrays():
    """4.1.148 search ranks CAP-ARRAY parts before single-chip MLCCs."""
    devices = [
        _cap("CA0612KRX7R9BB104", "CAP-ARRAY-SMD_0603-8P-L3.2-W1.6-BL", "C541605"),
        _cap("CGA3E2X8R1E104KT0Y0H", "C0603", "C342974"),
        _cap("C1608X5R1H104KT000N", "C0603", "C183163"),
    ]
    assert is_multi_element_device(devices[0])
    assert not is_multi_element_device(devices[1])
    ranked = rank_value_candidates(
        devices, desired_value="100nF", existing_footprint=None, package="0603", exclude_arrays=True
    )
    assert [d["name"] for d in ranked] == ["CGA3E2X8R1E104KT0Y0H", "C1608X5R1H104KT000N"]
    # Default selection keeps the original search-rank behaviour.
    picked = select_value_candidate(devices, desired_value="100nF", existing_footprint=None, package="0603")
    assert picked["name"] == "CA0612KRX7R9BB104"