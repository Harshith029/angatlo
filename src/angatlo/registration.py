"""Which FSSAI registration and which GST route a home food maker needs.

FSSAI: basic registration covers turnover up to Rs 1.5 crore from 1 April 2026
(FSSAI order of 13 March 2026). Daily-output limits were not re-checked for 2026,
so a high daily output only asks a café helper to confirm on FoSCoS.

GST: selling to another state needs GST registration (CGST Act, section 24(i)).
Below the threshold, an unregistered seller may sell through e-commerce apps
inside one state after enrolling with a PAN (Notification 34/2023-Central Tax).
"""
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType

from angatlo.areas import state_key

BASIC_REGISTRATION_LIMIT_RUPEES = 15_000_000  # Rs 1.5 crore
DAILY_OUTPUT_CHECK_KG = 100  # petty-manufacturer limit in the 2011 rules; confirm on FoSCoS
# Rs 40 lakh in most states, lower in a few. Her state is not known when this is worked out (a helper fills in her
# shop later) and nothing checks it then, so a maker under Rs 40 lakh but over a lower limit is told the PAN route.
GST_GOODS_THRESHOLD_RUPEES = 4_000_000
# Ten States and Union territories are left out of the Rs 40 lakh limit (Notification 10/2019-Central Tax, read in a
# published copy and in CBIC's "GST: An Update" of April 2019: cbic-gst.gov.in/pdf/01042019_GST-Concept-Status.pdf). They
# keep the limits of the CGST Act, section 22(1): Rs 10 lakh in the four "special category States" of its Explanation
# (iii), as changed from 1 February 2019, and Rs 20 lakh in the other six. CBIC's own page of section 22 did not open on
# 14 Dec, so its text was read in a search result; the GST Council's 31st meeting agenda (gstcouncil.gov.in/node/4678)
# names the same four. A helper confirms her State's limit.
RS_10_LAKH_STATES = ("Manipur", "Mizoram", "Nagaland", "Tripura")
RS_20_LAKH_STATES = ("Arunachal Pradesh", "Meghalaya", "Puducherry", "Sikkim", "Telangana", "Uttarakhand")
LOWEST_GST_GOODS_THRESHOLD_RUPEES = 1_000_000
_LOWER_LIMITS = MappingProxyType({
    **{state_key(name): LOWEST_GST_GOODS_THRESHOLD_RUPEES for name in RS_10_LAKH_STATES},
    **{state_key(name): 2_000_000 for name in RS_20_LAKH_STATES}})


def gst_goods_threshold(state: str | None) -> int:
    """The yearly sales above which a seller of goods in this State needs GST registration. A State not known keeps
    the usual Rs 40 lakh: the caller says so to her."""
    return _LOWER_LIMITS.get(state_key(state or ""), GST_GOODS_THRESHOLD_RUPEES)


class FssaiTier(str, Enum):
    REGISTRATION = "basic_registration"
    LICENCE = "licence"


class GstRoute(str, Enum):
    REGISTERED = "registered"
    NEEDS_REGISTRATION = "needs_registration"
    ENROL_WITH_PAN = "enrol_with_pan"


class GstReason(str, Enum):
    """Why the route applies. The agent tells her each reason in a message of its own, written to her."""

    REGISTERED = "registered"
    OTHER_STATES = "other_states"
    OVER_THRESHOLD = "over_threshold"
    PAN_ENROLMENT = "pan_enrolment"


@dataclass(frozen=True)
class FssaiResult:
    tier: FssaiTier
    reason: str
    helper_check: bool


@dataclass(frozen=True)
class GstResult:
    route: GstRoute
    reason: str  # for helpers and the record; she is told the code's own message
    keep_listings_in_state: bool
    code: GstReason


def _check_not_negative(name: str, value: float | None) -> None:
    if value is not None and value < 0:
        raise ValueError(f"{name} cannot be negative")


def fssai_tier(annual_turnover_rupees: int, daily_output_kg: float | None = None) -> FssaiResult:
    """Work out the FSSAI tier from turnover, flagging a high daily output for a helper."""
    _check_not_negative("annual_turnover_rupees", annual_turnover_rupees)
    _check_not_negative("daily_output_kg", daily_output_kg)
    if annual_turnover_rupees > BASIC_REGISTRATION_LIMIT_RUPEES:
        return FssaiResult(FssaiTier.LICENCE,
                           "Turnover is above Rs 1.5 crore, so she needs a licence; "
                           "a café helper checks whether it is a state or central licence.", True)
    if daily_output_kg is not None and daily_output_kg > DAILY_OUTPUT_CHECK_KG:
        return FssaiResult(FssaiTier.REGISTRATION,
                           f"Turnover fits basic registration, but making {daily_output_kg:g} kg a day "
                           "may need a licence; a café helper confirms on FoSCoS.", True)
    return FssaiResult(FssaiTier.REGISTRATION,
                       "Turnover is up to Rs 1.5 crore, so basic FSSAI registration is enough.", False)


def gst_route(annual_turnover_rupees: int, sells_to_other_states: bool, gst_registered: bool,
              state: str | None = None) -> GstResult:
    """Work out whether she can sell online without GST registration, and where."""
    _check_not_negative("annual_turnover_rupees", annual_turnover_rupees)
    if gst_registered:
        return GstResult(GstRoute.REGISTERED, "She has GST registration, so she can sell in any state.", False,
                         GstReason.REGISTERED)
    if sells_to_other_states:
        return GstResult(GstRoute.NEEDS_REGISTRATION,
                         "Selling to buyers in another state needs GST registration "
                         "(CGST Act, section 24(i)). Until then, listings stay in her state.", True,
                         GstReason.OTHER_STATES)
    if annual_turnover_rupees > gst_goods_threshold(state):
        return GstResult(GstRoute.NEEDS_REGISTRATION,
                         "Turnover is above the GST threshold, so she needs GST registration.", True,
                         GstReason.OVER_THRESHOLD)
    return GstResult(GstRoute.ENROL_WITH_PAN,
                     "She can sell online inside her own state after enrolling with her PAN "
                     "(Notification 34/2023-Central Tax).", True, GstReason.PAN_ENROLMENT)
