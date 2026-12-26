import pytest

from utils.name_sanitizer import sanitize_assistant_name_with_prefix, sanitize_name


@pytest.mark.parametrize("name, expected", [
    ("Excursión", "excursion"),
    ("Química orgànica", "quimica_organica"),
    ("Col·legi d'Enginyeria", "collegi_denginyeria"),
    ("Año español", "ano_espanol"),
    ("Excursio\u0301n", "excursion"),
    ("My  Test@Name!", "my_testname"),
    ("数学", "untitled"),
])
def test_accented_letters_become_plain_ones(name, expected):
    assert sanitize_name(name) == (expected, True)


def test_a_plain_name_is_left_alone():
    assert sanitize_name("test_123") == ("test_123", False)


def test_two_names_that_differ_only_in_accents_get_different_names():
    taken = {"7_quimica"}
    assert sanitize_assistant_name_with_prefix("Química", 7, taken.__contains__)[0] == "7_quimica_2"
