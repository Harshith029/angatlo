"""Where her listing may reach until she has GST registration: her own state's PIN codes, from India Post.

Most tests read conftest.PIN_DIRECTORY (the pin_directory fixture); the last reads the bundled file."""
import re

import pytest

from angatlo import areas


def test_her_states_pin_codes_leave_out_any_code_another_state_shares(pin_directory):
    """A code India Post lists under two states could take her listing into the other one."""
    assert areas.pincodes_in("Andhra Pradesh") == ("522001", "522002", "522003", "522005")
    assert areas.pincodes_in("Puducherry") == ("605001",)
    assert areas.pincodes_in("Atlantis") == ()


def test_each_pin_code_names_every_state_that_lists_it(pin_directory):
    assert areas.states_of("533464") == frozenset({"Andhra Pradesh", "Puducherry"})
    assert areas.states_of("522001") == frozenset({"Andhra Pradesh"})
    assert areas.states_of("999999") == frozenset()


@pytest.mark.parametrize("typed, state", [
    ("Andhra Pradesh", "Andhra Pradesh"), (" andhra   PRADESH ", "Andhra Pradesh"), ("AP", "Andhra Pradesh"),
    ("Pondicherry", "Puducherry"), ("TS", "Telangana"), ("Telangana.", "Telangana"),
    ("Dadra & Nagar Haveli and Daman & Diu", "The Dadra and Nagar Haveli and Daman and Diu"),
])
def test_a_state_a_helper_typed_is_found_by_india_posts_name(pin_directory, typed, state):
    assert areas.state_named(typed) == state


@pytest.mark.parametrize("typed", ["", "Andhra", "Guntur", "Atlantis", "AP TS"])
def test_a_state_it_does_not_know_is_never_guessed(pin_directory, typed):
    assert areas.state_named(typed) is None


def test_pin_ranges_join_only_codes_that_follow_one_another():
    assert areas.pin_ranges(["522005", "522001", "522003", "522002"]) == "522001-522003,522005"
    assert areas.pin_ranges(["605001"]) == "605001"
    assert areas.pin_ranges([]) == ""


@pytest.mark.parametrize("typed", ["Daman and Diu", "Dadra & Nagar Haveli", "DH"])
def test_the_old_union_territories_are_found_under_their_merged_name(pin_directory, typed):
    """Dadra and Nagar Haveli, and Daman and Diu, became one union territory in 2020."""
    assert areas.state_named(typed) == "The Dadra and Nagar Haveli and Daman and Diu"


def test_a_directory_with_two_spellings_of_one_state_is_refused(tmp_path, monkeypatch):
    """Review, 2 Dec: two spellings would split one state's codes, and her area would be half her state."""
    data = tmp_path / "state_pincodes.csv"
    data.write_text("state,pincode\nOdisha,751001\nOrissa,751002\n", encoding="utf-8")
    monkeypatch.setattr(areas, "DATA", data)
    areas.directory.cache_clear()
    try:
        with pytest.raises(ValueError, match="Odisha and Orissa"):
            areas.directory()
    finally:
        areas.directory.cache_clear()


def test_a_code_far_from_its_states_other_codes_is_left_out_as_a_likely_mistake(tmp_path, monkeypatch):
    """2 Dec, India Post's real directory: Telangana listed 799001 (Agartala, in Tripura) and two states listed
    Army Post Office codes (90xxxx). Such a code would take her listing to another state, so it is left out;
    that can only narrow her area. A prefix with a few codes of its own, like Mohali's 160 in Punjab, stays."""
    rows = [*(f"Telangana,{500001 + n}" for n in range(60)), "Telangana,799001", "Telangana,900056",
            *(f"Punjab,{140001 + n}" for n in range(60)), *(f"Punjab,{160055 + n}" for n in range(3))]
    data = tmp_path / "state_pincodes.csv"
    data.write_text("state,pincode\n" + "\n".join(rows) + "\n", encoding="utf-8")
    monkeypatch.setattr(areas, "DATA", data)
    areas.directory.cache_clear()
    try:
        assert "799001" not in areas.pincodes_in("Telangana") and "900056" not in areas.pincodes_in("Telangana")
        assert len(areas.pincodes_in("Telangana")) == 60 and "160055" in areas.pincodes_in("Punjab")
        assert areas.states_of("799001") == frozenset()  # unknown, so a real Tripura shop is not refused it
    finally:
        areas.directory.cache_clear()


def test_a_damaged_directory_is_refused_rather_than_read_wrong(tmp_path, monkeypatch):
    data = tmp_path / "state_pincodes.csv"
    data.write_text("state,pincode\nAndhra Pradesh,52200\n", encoding="utf-8")
    monkeypatch.setattr(areas, "DATA", data)
    areas.directory.cache_clear()
    try:
        with pytest.raises(ValueError, match="line 2"):
            areas.directory()
    finally:
        areas.directory.cache_clear()


def test_the_bundled_directory_covers_every_state_with_6_digit_codes():
    """India Post's All India Pincode Directory, as cli/pincodes.py kept it (see india_post/README.md)."""
    directory = areas.directory()
    assert len(directory.states) >= 36  # 28 states and 8 union territories
    assert all(re.fullmatch(r"[1-9][0-9]{5}", code) for codes in directory.by_state.values() for code in codes)
    assert "522001" in areas.pincodes_in("Andhra Pradesh")  # Guntur, where the test shops are
    assert "500001" in areas.pincodes_in("Telangana")  # Hyderabad
