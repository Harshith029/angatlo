"""The settings a container needs: where it listens, which browser draws labels, the demo helper, and Render's own
variables (ADR 0005). Today's behaviour stays the default."""
import pytest

from angatlo.settings import ConfigError, Settings

BASE = {"SARVAM_API_KEY": "k"}


def load(**extra: str) -> Settings:
    return Settings.from_env({**BASE, **extra})


def test_the_defaults_are_todays_behaviour():
    settings = load()
    assert (settings.host, settings.browser_channel) == ("127.0.0.1", "msedge")
    assert (settings.demo_helper, settings.trust_forwarded, settings.port) == (False, False, 8000)


def test_the_container_settings_are_read():
    settings = load(ANGATLO_HOST="0.0.0.0", ANGATLO_BROWSER_CHANNEL="chromium", ANGATLO_DEMO_HELPER="on",
                    ANGATLO_TRUST_FORWARDED="on")
    assert (settings.host, settings.browser_channel) == ("0.0.0.0", "chromium")
    assert settings.demo_helper is True and settings.trust_forwarded is True


@pytest.mark.parametrize("name, value", [
    ("ANGATLO_HOST", "example.com"), ("ANGATLO_HOST", "0.0.0.0; rm"), ("ANGATLO_BROWSER_CHANNEL", "firefox"),
    ("ANGATLO_DEMO_HELPER", "yes"), ("ANGATLO_DEMO_HELPER", "ON"), ("ANGATLO_TRUST_FORWARDED", "1"),
    ("PORT", "80"), ("PORT", "abc"), ("RENDER_EXTERNAL_HOSTNAME", "Not A Host"),
])
def test_a_badly_formed_value_is_refused_by_its_name_only(name, value):
    with pytest.raises(ConfigError) as error:
        load(**{name: value})
    assert name in str(error.value) and value not in str(error.value)


def test_render_s_port_is_used_when_the_bots_own_is_not_set():
    assert load(PORT="10000").port == 10000
    assert load(PORT="10000", ANGATLO_PORT="8055").port == 8055


def test_render_s_port_cannot_be_the_consoles_port():
    with pytest.raises(ConfigError):
        load(PORT="8001")


def test_render_s_own_host_name_is_the_public_host_unless_one_is_set():
    assert load(RENDER_EXTERNAL_HOSTNAME="angatlo.onrender.com").public_host == "angatlo.onrender.com"
    both = load(RENDER_EXTERNAL_HOSTNAME="angatlo-x1.onrender.com", ANGATLO_PUBLIC_HOST="chat.example.org")
    assert both.public_host == "chat.example.org"


def test_the_demo_helper_never_runs_on_whatsapp():
    env = {"ANGATLO_CHANNEL": "whatsapp", "WHATSAPP_TOKEN": "t", "WHATSAPP_PHONE_NUMBER_ID": "1",
           "WHATSAPP_APP_SECRET": "s", "WHATSAPP_VERIFY_TOKEN": "v"}
    with pytest.raises(ConfigError, match="ANGATLO_DEMO_HELPER"):
        load(**env, ANGATLO_DEMO_HELPER="on")
