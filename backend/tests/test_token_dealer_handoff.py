"""Key handoff and notice acceptance. All credentials here belong to the fake proxy."""
from dataclasses import replace
from html import unescape
import json
import re
import shutil
import subprocess

import pytest

from lamb.token_dealer import lti
from lamb.token_dealer.admin import apply_update, settings_view
from lamb.token_dealer.examples import public_endpoint, setup_examples
from lamb.token_dealer.settings import SettingsError, from_org_config
from tests.test_token_dealer_lti import configure, env, LTI_ACTIVITY, PREFIX  # noqa: F401


def _student(env):
    activity = configure(env, pool_tokens='50000', slot_tokens='2000')
    token = lti.make_token({'type': 'student', 'activity_id': activity['id'], 'lms_user_id': 'student',
                            'lms_email': 's@example.invalid', 'name': 'Sasha'})
    return activity, token


def test_key_in_one_place_and_in_no_snippet(env):
    activity, token = _student(env)
    env.store.update_activity(activity['id'], models=['model-A', 'model B'])
    page = env.client.post(PREFIX + '/student', data={'token': token})
    assert 'Individual support' in page.text and 'Class analysis' in page.text
    assert 'Retention.' in page.text and 'separate notice and consent' in page.text
    assert 'sk-secret' not in page.text and 'name="accept"' in page.text
    data = {'token': token, 'accept': lti.NOTICE_VERSION}
    issued = env.client.post(PREFIX + '/issue', data=data)
    assert issued.text.count('sk-secret-1') == 1
    assert 'Copy key' in issued.text and issued.text.count('Copy model name') == 2
    assert all('sk-secret' not in s for s in re.findall(r'<pre[^>]*>(.*?)</pre>', issued.text, re.S))
    reopened = env.client.post(PREFIX + '/student', data={'token': token})
    assert 'sk-secret-1' not in reopened.text and 'Copy key' not in reopened.text
    assert 'Copy base URL' in reopened.text and 'model B' in reopened.text
    teacher = lti.make_token({'type': 'manage', 'activity_id': activity['id'], 'lms_user_id': 'teacher-1'})
    managed = env.client.post(PREFIX + '/manage', data={'token': teacher})
    nonces = set()
    for r in (page, issued, reopened, managed):
        assert r.status_code == 200 and 'no-store' in r.headers['cache-control']
        assert r.headers['referrer-policy'] == 'no-referrer'
        assert '<script src=' not in r.text and 'cdn.tailwindcss.com' not in r.text
        csp = r.headers['content-security-policy']
        nonce, = set(re.findall(r'nonce="([^"]+)"', r.text))
        assert "default-src 'none'" in csp and f"script-src 'nonce-{nonce}'" in csp
        assert nonce not in nonces
        nonces.add(nonce)


def test_notice_edits_keep_the_original_tick_on_issue_and_rotation(env):
    activity, token = _student(env)
    fields = {'notice_retention': '  Until term end.  ', 'notice_contact': 'Office <staff@example.invalid>'}
    cfg = apply_update({}, fields, False, env={})
    assert settings_view(cfg, False, {})['notice_retention'] == 'Until term end.'
    old = env.settings['s'].notice_version
    school = from_org_config(cfg, {})
    env.settings['s'] = replace(env.settings['s'], notice_retention=school.notice_retention,
                                notice_contact=school.notice_contact)
    page = env.client.post(PREFIX + '/issue', data={'token': token, 'accept': old})
    assert 'sk-secret-1' in page.text and 'Office &lt;staff@example.invalid&gt;' in page.text
    key = env.store.get_current_key(activity['id'], 'student')
    assert key['notice_version'] == old and key['notice_accepted_at']
    page = env.client.post(PREFIX + '/student', data={'token': token})
    current = env.settings['s'].notice_version
    assert current != old and f'value="{current}"' in page.text and 'Until term end.' in page.text
    env.settings['s'] = replace(env.settings['s'], notice_contact='New contact')
    assert env.store.get_current_key(activity['id'], 'student') == key
    data = {'token': token, 'rotate': '1', 'current_key': key['id']}
    unchecked = env.client.post(PREFIX + '/issue', data=data)
    assert 'accept the notice' in unchecked.text and 'sk-secret-' not in unchecked.text
    page = env.client.post(PREFIX + '/issue', data={**data, 'accept': current})
    assert 'New contact' in page.text and 'sk-secret-2' in page.text
    replacement = env.store.get_current_key(activity['id'], 'student')
    assert replacement['id'] != key['id'] and replacement['notice_version'] == current


@pytest.mark.parametrize('bad', [{'notice_contact': 'X'*201}, {'notice_retention': 'X'*601},
                                 {'notice_retention': []}, {'notice_contact': 'a\0b'}])
def test_bad_notice_settings(bad):
    with pytest.raises(SettingsError):
        apply_update({}, bad, False, env={})


def test_stale_student_cannot_get_a_key_for_a_different_school(env):
    activity, token = _student(env)
    env.store.db.get_lti_activity_by_resource_link = lambda rid: {**LTI_ACTIVITY, 'organization_id': 2}
    assert env.client.post(PREFIX + '/student', data={'token': token}).status_code == 404
    assert env.client.post(PREFIX + '/issue', data={'token': token, 'accept': lti.NOTICE_VERSION}).status_code == 404
    assert env.store.get_current_key(activity['id'], 'student') is None


@pytest.mark.parametrize('value', ['https://name:secret@school.invalid', 'https://school.invalid?secret=1',
                                   'https://[::', 'https://s:invalid', 'https://x/\n', 'file:///path'])
def test_private_or_invalid_endpoint_is_never_a_public_snippet(value):
    assert public_endpoint(value) == '' and setup_examples('', ['m']) == []


def test_http_outside_loopback_does_not_offer_commands():
    assert setup_examples('http://gateway.invalid/v1', ['m']) == [{'name':'m'}]
    assert setup_examples('https://gateway.invalid/v1', ['line\nbreak', ' ', None]) == []


@pytest.mark.skipif(not (shutil.which('bash') and shutil.which('curl')), reason='requires Bash and curl')
def test_copy_commands_use_exact_alias_and_prompt_for_the_key(env):
    import http.server
    import threading

    requests = []

    class Local(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append((self.path, self.headers['Authorization'],
                             json.loads(self.rfile.read(int(self.headers['content-length'])))))
            self.send_response(200)
            self.end_headers()

    with http.server.HTTPServer(('127.0.0.1', 0), Local) as server:
        thread = threading.Thread(target=server.handle_request, daemon=True)
        server.timeout = 5
        thread.start()
        activity, token = _student(env)
        alias = "L'école \"demo\" & lab $TERM"
        env.store.update_activity(activity['id'], models=[alias])
        root = f'http://127.0.0.1:{server.server_port}/gateway'
        env.settings['s'] = replace(env.settings['s'], public_url=root + '/v1')
        page = env.client.post(PREFIX + '/issue', data={'token': token, 'accept': lti.NOTICE_VERSION})

        def run(name, before=''):
            snippet = unescape(re.search(rf'<pre id="{name}-1">(.*?)</pre>', page.text, re.S).group(1))
            assert 'sk-secret' not in snippet
            result = subprocess.run(['bash','--noprofile','--norc','-c',before + snippet],
                                    env={'PATH': '/usr/bin:/bin:/usr/local/bin'}, text=True,
                                    input='fixture-only-key\n', capture_output=True, timeout=6, check=True)
            assert 'fixture-only-key' not in result.stdout + result.stderr
            return result.stdout

        run('probe')
        thread.join(timeout=5)
        assert requests == [('/gateway/v1/chat/completions', 'Bearer fixture-only-key',
                             {'model':alias, 'messages':[{'role':'user','content':'hello'}]})]
        # Check the arguments in an in-process stand-in. Never start a real model client.
        config = run('claude', 'claude() { test "$ANTHROPIC_AUTH_TOKEN" = fixture-only-key && '
                     'printf "%s\\n" "$ANTHROPIC_BASE_URL" "$ANTHROPIC_MODEL"; }\n')
        assert config.splitlines() == ['', root, alias]
