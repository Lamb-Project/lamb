"""JAP ANA-02, 2 December 2026: an unquoted multi-word name got a bare arity error,
and LEGATUS asked the teacher for the exact name instead of quoting it."""
import pytest
from lamb.aac.liteshell.shell import prepare_command


def test_an_unquoted_name_gets_the_quoted_command():
    with pytest.raises(ValueError) as exc:
        prepare_command('lamb assistant get prova carles')
    message = str(exc.value)
    assert message.startswith('assistant.get expects 1..1 positional arguments and got 2.')
    assert 'lamb assistant get "prova carles"' in message
    assert 'Do not ask the user to spell a name again.' in message
    key, args, _ = prepare_command('lamb assistant get "prova carles"')[:3]
    assert key == 'assistant.get' and args == ['prova carles']


def test_the_hint_keeps_the_leading_arguments():
    with pytest.raises(ValueError) as exc:
        prepare_command('lamb kb query 12 how many bees')
    assert 'lamb kb query 12 "how many bees"' in str(exc.value)


def test_too_few_arguments_and_no_arguments_allowed_keep_the_plain_message():
    for command, expected in [('lamb assistant get', 'assistant.get expects 1..1 positional arguments'),
                              ('lamb plan status extra', 'plan.status expects 0..0 positional arguments')]:
        with pytest.raises(ValueError) as exc:
            prepare_command(command)
        assert str(exc.value) == expected


def test_a_moodle_command_gets_the_quoted_command_too():
    """JAP round 4, DEMO run n: 'moodle course search Rooftop Apiculture 204'."""
    from lamb.moodle.contract import prepare_moodle
    with pytest.raises(ValueError) as exc:
        prepare_moodle('moodle course search Rooftop Apiculture 204')
    message = str(exc.value)
    assert message.startswith('Got unexpected extra arguments (Apiculture 204). If "Rooftop Apiculture 204" is one value')
    assert 'moodle course search "Rooftop Apiculture 204"' in message
    assert prepare_moodle('moodle course search "Rooftop Apiculture 204"')[1] == {'query': 'Rooftop Apiculture 204'}
    with pytest.raises(ValueError) as exc:
        prepare_moodle('moodle course inventory 54 extra --modname resource')
    assert 'moodle course inventory "54 extra" --modname resource' in str(exc.value)
    with pytest.raises(ValueError) as exc:
        prepare_moodle('moodle course inventory')
    assert 'is one value' not in str(exc.value)
