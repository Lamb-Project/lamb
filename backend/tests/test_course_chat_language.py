"""Carry only a supported language from a verified launch, including the first notice."""
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from lamb.lti13 import CLAIM, protocol
from lamb.modules.chat import student
from tests.test_chat_transcript_notice import CTX, _token, mod
from tests.test_lti13 import env, launch
from tests.test_student_uploads import place


@pytest.mark.parametrize("language,expected,label", [
    ("ca_ES", "ca", "Entra al xat"),
    ("es-ES", "es", "Entrar en el chat"),
    ("eu", "eu", "Sartu txatean"),
    ("en-US", "en", "Enter the chat"),
])
@pytest.mark.parametrize("named", [True, False])
def test_first_and_next_chat_agree_with_the_course(mod, language, expected, label, named):
    mod.activity["identify_chat_originator"] = named
    ctx = SimpleNamespace(**vars(CTX), launch_locale=language, browser_locale="es")
    screen = mod.m.on_student_launch(ctx)
    html = screen.body.decode()
    assert f'lang="{expected}"' in html and label in html
    assert "LEGATUS" in html and "Creator" in html
    from lamb.modules.chat.notices import NOTICES
    messages = NOTICES[expected]
    assert messages["named" if named else "anonymous"] in html
    assert messages["anonymous" if named else "named"] not in html
    first = mod.client.post('/lamb/v1/modules/chat/enter', data={'token': _token(screen)})
    for opened in (first, mod.m.on_student_launch(ctx)):
        assert opened.status_code == 303
        assert parse_qs(urlsplit(opened.headers['location']).query) == {"activity": ["9"], "lang": [expected]}


def test_browser_can_localize_a_notice_without_changing_a_saved_language(mod):
    ctx = SimpleNamespace(**vars(CTX), launch_locale="zz", browser_locale="ca-ES")
    screen = mod.m.on_student_launch(ctx)
    assert 'Entra al xat' in screen.body.decode()
    opened = mod.client.post('/lamb/v1/modules/chat/enter', data={'token': _token(screen)})
    assert opened.headers['location'].endswith('/student?activity=9')


@pytest.mark.parametrize("claims,expected", [
    ({"locale": "eu_ES"}, "eu"),
    ({CLAIM + "launch_presentation": {"locale": "es_MX"}, "locale": "en"}, "es"),
    ({CLAIM + "launch_presentation": {"locale": "xx"}, "locale": "ca-ES"}, "ca"),
    ({"locale": {"label": "unavailable"}}, ""),
])
def test_verified_platform_preferences(env, claims, expected):
    info = protocol.validate_launch(launch(env, claims), env.store)
    assert info["launch_locale"] == expected


def test_frame_uses_only_a_language_code_alongside_the_ticket(place):
    aid = place["activity"]["id"]
    page = student.launch(place["activity"], "Learner", "Learner", "pref", locale="ca_ES", embedded=True)
    html = page.body.decode()
    assert 'name="lang" value="ca"' in html
    ticket = re.search(r'name="ticket" value="([^"]+)"', html).group(1)
    response = place["client"].post(f"{student.PREFIX}/{aid}/start",
                                    data={"ticket": ticket, "lang": "ca"}, follow_redirects=False)
    assert parse_qs(urlsplit(response.headers["location"]).query) == {"activity": [str(aid)], "lang": ["ca"]}
