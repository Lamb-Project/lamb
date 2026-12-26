"""Run the actual Creator route, access controls and storage with an offline provider."""

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest

from lamb.evaluaitor.ai_generator import AIRubricGenerator
from lamb.evaluaitor.rubric_database import RubricDatabaseManager
from tests.test_admin_keys import place


@pytest.fixture
def saved(place):
    user = place["people"]["member"][0]["email"]
    data = {
        "title": "Exposició", "description": "Mostra un exemple.",
        "metadata": {"createdAt": "earlier", "modifiedAt": "now", "author": "private-author"},
        "scoringType": "points", "maxScore": 10,
        "criteria": [{"id": "c1", "name": "Evidència", "weight": 100,
                      "description": "Exemple", "other": "private-field",
                      "levels": [{"id": "l1", "score": 0, "label": "No", "description": "Absent"},
                                 {"id": "l2", "score": 1, "label": "Sí", "description": "Citat"}]}],
    }
    manager = RubricDatabaseManager()
    row = manager.create_rubric(data, user, place["orgs"]["home"])
    key = row["rubric_id"]
    before = manager.get_rubric_by_id(key, user)
    assert before
    yield key, before
    assert manager.get_rubric_by_id(key, user) == before
    manager.delete_rubric(key, user)


def preview(room, key, prompt="Afegeix un exemple més.", who="member", number=None):
    headers = {**room["people"][who][1], **({"Idempotency-Key": number} if number else {})}
    return room["client"].post(f"/creator/rubrics/{key}/ai-modify", data={"prompt": prompt}, headers=headers)


@pytest.fixture
def offline(monkeypatch):
    def init(self, user_email):
        self.user_email = user_email
        self.default_model = "configured-test-model"

    monkeypatch.setattr(AIRubricGenerator, "__init__", init)
    provider = Mock()
    monkeypatch.setattr(AIRubricGenerator, "_call_llm", provider)
    return provider


def test_preview_preserves_identity_and_metadata_without_persisting(place, saved, offline):
    key, row = saved

    def revise(prompt, model):
        assert model == "configured-test-model"
        assert all(value not in prompt for value in (key, row["owner_email"], "private-author", "private-field"))
        payload = json.loads(prompt.split("\n", 1)[1])
        assert payload["request"] == "Afegeix un exemple més."
        proposed = payload["original"]
        assert proposed["title"] == "Exposició"
        proposed.update(title="Revisió", rubricId="wrong", metadata={"author": "other"}, is_public=True)
        return json.dumps({"rubric": proposed, "explanation": "Nou títol"})

    offline.side_effect = revise
    reply = preview(place, key)
    assert reply.status_code == 200, reply.text
    data = reply.json()
    assert data["success"] and data["explanation"] == "Nou títol"
    assert data["rubric"]["title"] == "Revisió"
    assert data["rubric"]["rubricId"] == key
    assert data["rubric"]["metadata"] == row["rubric_data"]["metadata"]
    assert "is_public" not in data["rubric"]
    assert data["changes_summary"] == {"changed_fields": ["title"]}
    offline.assert_called_once()


def test_input_and_access_checked_before_generation(place, saved, offline):
    key, _ = saved
    for prompt in ("", "      short  ", "x" * 1001):
        assert preview(place, key, prompt).status_code == 422
    for who in ("orgadmin", "stranger"):
        assert preview(place, key, who=who).status_code == 404
    assert preview(place, "missing").status_code == 404
    offline.assert_not_called()


@pytest.mark.parametrize("problem", ["offline", "non-json", "empty", "total", "boolean", "duplicate", "nan"])
def test_failed_provider_or_invalid_response_is_not_a_preview(place, saved, offline, problem):
    key, row = saved
    draft = json.loads(json.dumps(row["rubric_data"]))
    criterion = draft["criteria"][0]
    if problem == "offline":
        offline.side_effect = RuntimeError("private-provider-error")
    elif problem == "non-json":
        offline.return_value = "plain text"
    else:
        if problem == "empty":
            draft["criteria"] = []
        if problem == "total":
            criterion["weight"] = 60
        if problem == "boolean":
            draft["maxScore"] = True
        if problem == "duplicate":
            criterion["levels"][1]["id"] = criterion["levels"][0]["id"]
        if problem == "nan":
            criterion["levels"][1]["score"] = float("nan")
        offline.return_value = json.dumps({"rubric": draft, "explanation": "private-text"})
    reply = preview(place, key)
    assert reply.status_code == 502
    assert "private" not in reply.text
    offline.assert_called_once()


def test_unconfigured_generator_returns_service_error(place, saved, monkeypatch):
    monkeypatch.setattr(AIRubricGenerator, "__init__", Mock(side_effect=ValueError("private-config")))
    reply = preview(place, saved[0])
    assert reply.status_code == 503
    assert "private" not in reply.text


def test_a_repeated_request_returns_the_first_preview_without_paying_again(place, saved, offline):
    key, row = saved
    draft = {**row["rubric_data"], "title": "Revisió"}
    offline.return_value = json.dumps({"rubric": draft, "explanation": "Nou títol"})
    number = str(uuid4())
    first = preview(place, key, number=number)
    assert first.status_code == 200 and first.json()["changes_summary"] == {"changed_fields": ["title"]}
    assert preview(place, key, number=number).json() == first.json()
    offline.assert_called_once()
    assert preview(place, key, "Una altra petició.", number=number).status_code == 409
    preview(place, key, number=str(uuid4()))
    assert offline.call_count == 2


def test_a_failed_preview_with_a_number_can_be_reported_and_started_again(place, saved, offline):
    key, row = saved
    offline.side_effect = RuntimeError("private-provider-error")
    number = str(uuid4())
    for _ in range(2):
        reply = preview(place, key, number=number)
        assert reply.status_code == 200 and reply.json()["success"] is False
        assert "private" not in reply.text
    offline.assert_called_once()


def test_repeating_an_edit_without_ids_is_not_a_conflict(place):
    room, (user, headers) = place["client"], place["people"]["member"]
    levels = [{"score": n, "label": str(n), "description": "Evidence"} for n in (0, 1)]
    criteria = [{"name": "Evidence", "description": "Cited", "weight": 100, "levels": levels}]
    form = {"title": "Essay", "criteria": json.dumps(criteria)}
    made = room.post("/creator/rubrics", data=form, headers=headers)
    assert made.status_code == 200, made.text
    url = "/creator/rubrics/" + made.json()["rubric"]["rubric_id"]
    edit = {**form, "title": "Long essay", "revision": room.get(url, headers=headers).json()["revision"]}
    first, again = (room.put(url, data=edit, headers=headers) for _ in range(2))
    assert first.status_code == again.status_code == 200, again.text
    assert again.json() == first.json()
    other = room.put(url, data={**edit, "title": "Another edit"}, headers=headers)
    assert other.status_code == 409
    RubricDatabaseManager().delete_rubric(url.rsplit("/", 1)[1], user["email"])
