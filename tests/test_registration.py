import pytest

from angatlo.agent.messages import MESSAGES
from angatlo.registration import FssaiTier, GstReason, GstRoute, fssai_tier, gst_route


def test_small_turnover_needs_basic_registration():
    assert fssai_tier(annual_turnover_rupees=1_000_000).tier == FssaiTier.REGISTRATION


def test_exactly_one_and_a_half_crore_is_still_basic_registration():
    assert fssai_tier(annual_turnover_rupees=15_000_000).tier == FssaiTier.REGISTRATION


def test_turnover_above_one_and_a_half_crore_needs_a_licence():
    result = fssai_tier(annual_turnover_rupees=20_000_000)
    assert result.tier == FssaiTier.LICENCE
    assert result.helper_check


def test_high_daily_output_asks_a_helper_to_confirm():
    result = fssai_tier(annual_turnover_rupees=1_000_000, daily_output_kg=150)
    assert result.tier == FssaiTier.REGISTRATION
    assert result.helper_check
    assert "150" in result.reason


def test_negative_turnover_is_rejected():
    with pytest.raises(ValueError):
        fssai_tier(annual_turnover_rupees=-1)


def test_gst_registered_seller_can_sell_in_any_state():
    result = gst_route(annual_turnover_rupees=1_000_000, sells_to_other_states=True, gst_registered=True)
    assert result.route == GstRoute.REGISTERED


def test_selling_to_other_states_needs_gst_registration():
    result = gst_route(annual_turnover_rupees=1_000_000, sells_to_other_states=True, gst_registered=False)
    assert result.route == GstRoute.NEEDS_REGISTRATION
    assert "another state" in result.reason


def test_small_in_state_seller_can_enrol_with_pan():
    result = gst_route(annual_turnover_rupees=1_000_000, sells_to_other_states=False, gst_registered=False)
    assert result.route == GstRoute.ENROL_WITH_PAN
    assert result.keep_listings_in_state


def test_turnover_above_the_gst_threshold_needs_registration():
    result = gst_route(annual_turnover_rupees=5_000_000, sells_to_other_states=False, gst_registered=False)
    assert result.route == GstRoute.NEEDS_REGISTRATION


@pytest.mark.parametrize("sales, other_states, registered, reason", [
    (1_000_000, True, True, GstReason.REGISTERED),
    (1_000_000, True, False, GstReason.OTHER_STATES),
    (5_000_000, False, False, GstReason.OVER_THRESHOLD),
    (1_000_000, False, False, GstReason.PAN_ENROLMENT),
])
def test_each_gst_answer_names_its_reason_so_she_is_told_it_in_her_own_words(sales, other_states, registered, reason):
    """Live test, 2 Dec: the reason was sent to her as written for helpers ("listings stay in her state")."""
    result = gst_route(annual_turnover_rupees=sales, sells_to_other_states=other_states, gst_registered=registered)
    assert result.code == reason


# ---------- BUG-13: a few states have a lower GST limit for goods ----------

RS_10_LAKH = ("Manipur", "Mizoram", "Nagaland", "Tripura")  # CGST Act, section 22, Explanation (iii)
RS_20_LAKH = ("Arunachal Pradesh", "Meghalaya", "Puducherry", "Sikkim", "Telangana", "Uttarakhand")
LIMITS = [*((state, 1_000_000) for state in RS_10_LAKH), *((state, 2_000_000) for state in RS_20_LAKH),
          *((state, 4_000_000) for state in ("Andhra Pradesh", "Karnataka", None))]


@pytest.mark.parametrize("state, limit", LIMITS)
def test_a_seller_of_goods_needs_gst_registration_only_above_the_limit_of_her_state(state, limit):
    """14 Dec: all ten States had Rs 20 lakh, so a maker in Nagaland with Rs 15 lakh was told that a PAN is enough."""
    def route(sales):
        return gst_route(annual_turnover_rupees=sales, sells_to_other_states=False, gst_registered=False, state=state)
    assert route(limit).route == GstRoute.ENROL_WITH_PAN
    above = route(limit + 1)
    assert (above.route, above.code) == (GstRoute.NEEDS_REGISTRATION, GstReason.OVER_THRESHOLD)


def test_the_note_about_lower_limits_names_each_state_with_its_own_limit():
    sentences = MESSAGES["gst_state_unknown"].split(". ")
    for limit, states in (("Rs 10 lakh", RS_10_LAKH), ("Rs 20 lakh", RS_20_LAKH)):
        [about] = [sentence for sentence in sentences if limit in sentence]
        assert [state for state in RS_10_LAKH + RS_20_LAKH if state in about] == list(states)
