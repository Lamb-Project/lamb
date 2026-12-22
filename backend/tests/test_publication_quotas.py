"""Publication access and historical limit rows."""
from contextlib import closing
from uuid import uuid4

import pytest

from tests.test_admin_keys import place, assistant


def publish(room, aid, state=True, who="member"):
    return room["client"].put(f"/creator/assistant/publish/{aid}", headers=room["people"][who][1],
                              json={"publish_status": state})


def make(room, who="member"):
    owner = room["people"][who][0]
    return assistant(room["db"], owner["organization_id"], owner["email"], "Limit-" + uuid4().hex[:8], False)


def test_old_limits_do_not_block_publication_or_withdrawal(place):
    db = place["db"]
    member = place["people"]["member"][0]
    with closing(db.get_connection()) as c, c:
        c.execute(f"""INSERT INTO {db.table_prefix}publication_limits
            (organization_id, creator_id, max_published_assistants) VALUES (?, ?, 0)""",
            (member["organization_id"], member["id"]))
    ids = [make(place) for _ in range(6)]
    for aid in ids:
        assert publish(place, aid).status_code == 200
    assert all(db.get_assistant_by_id_with_publication(aid)["published"] for aid in ids)
    assert publish(place, ids[-1], False).status_code == 200
    assert not db.get_assistant_by_id_with_publication(ids[-1])["published"]
    assert db.get_assistant_by_id_with_publication(ids[0])["published"]
    profile = place["client"].get("/creator/me", headers=place["people"]["member"][1]).json()["data"]
    assert not {"max_published_assistants", "quota_source", "can_publish", "published_assistants_count"} & profile.keys()


@pytest.mark.parametrize("who", ["orgadmin", "system"])
def test_publication_still_checks_ownership(place, who):
    aid = make(place, who)
    assert publish(place, aid, who=who).status_code == 200
    assert publish(place, aid, who="member").status_code == (404 if who == "system" else 403)


def test_publication_name_collision_keeps_existing_link(place):
    room, db = place, place["db"]
    owner = room["people"]["orgadmin"][0]["email"]
    first, second = make(room, "orgadmin"), make(room, "orgadmin")
    assert db.publish_assistant(first, "one", owner, "one", "one", "shared-link")
    assert db.publish_assistant(second, "two", owner, "two", "two", "shared-link") is False
    assert db.get_published_assistant_by_oauth_consumer("shared-link")["assistant_id"] == first
