"""Offline checks for the native-chat teacher. No Docker or provider needed."""
import unittest
from copy import deepcopy
from jap_evidence import pending_evidence, remaining_reads


def event(operation, data, chat_id="", actor="teacher", ok=True):
    return {"actor": actor, "operation": operation, "chat_id": chat_id,
            "response": {"success": ok, "data": data}}


def fixture():
    rows = [{"id": uid, "message_count": 1} for uid in ("named", "private", "other")]
    return [
        event("inventory", {"chats": rows, "total": len(rows), "has_more": False}),
        event("analysis", {"conversations": [{"chat_id": row["id"]} for row in rows]}),
        event("inventory", {}, actor="colleague", ok=False),
        event("analysis", {}, actor="colleague", ok=False),
        *[event("transcript", {"id": row["id"], "messages": [{"content": "Hi"}]}, row["id"])
          for row in rows],
    ]


class TeacherReads(unittest.TestCase):
    def test_unread_reminder_names_the_role_without_supplying_answers(self):
        calls = fixture()[:4] + [dict(fixture()[4], actor="colleague")]
        pending = pending_evidence(calls)
        reminder = remaining_reads(pending)
        self.assertIn('"actor":"teacher"', reminder["observation"])
        self.assertIn('"operation":"transcript"', reminder["observation"])
        self.assertEqual(reminder["pending"]["unread"], ["named", "other", "private"])
        self.assertNotIn("Hi", str(reminder))
        self.assertEqual(pending_evidence(calls), pending)

    def test_other_missing_actions_do_not_suggest_extra_transcripts(self):
        reminder = remaining_reads({"colleague": ["inventory"]})
        self.assertNotIn("transcript", reminder["observation"])
        self.assertEqual(reminder["pending"], {"colleague": ["inventory"]})

    def test_analysis_is_not_a_substitute_for_reading_each_transcript(self):
        calls = fixture()[:-2]
        self.assertEqual(pending_evidence(calls)["unread"], ["other", "private"])
        self.assertEqual(pending_evidence(calls + calls[-1:])["unread"], ["other", "private"])

    def test_teacher_cannot_finish_after_reading_only_the_named_and_private_samples(self):
        self.assertEqual(pending_evidence(fixture()[:-1]), {"unread": ["other"]})

    def test_require_the_matching_full_response_in_the_teacher_role(self):
        for kind in ("denial", "wrong_chat", "wrong_role", "empty"):
            with self.subTest(kind=kind):
                calls = fixture()
                last = calls[-1]
                if kind == "denial":
                    last["response"]["success"] = False
                if kind == "wrong_chat":
                    last["response"]["data"]["id"] = "named"
                if kind == "wrong_role":
                    last["actor"] = "colleague"
                if kind == "empty":
                    last["response"]["data"]["messages"] = []
                self.assertEqual(pending_evidence(calls), {"unread": ["other"]})

    def test_repeated_or_partial_inventory_cannot_hide_work(self):
        calls = fixture()
        partial = deepcopy(calls[0])
        partial["response"]["data"]["chats"].pop()
        self.assertIn("inventory", pending_evidence([partial, *calls[1:]])["teacher"])
        self.assertEqual(pending_evidence(calls[:-1] + [partial]), {"unread": ["other"]})
        partial["response"]["data"]["total"] = 2
        self.assertEqual(pending_evidence(calls[:-1] + [partial]), {"unread": ["other"]})

    def test_both_colleague_attempts_required_even_when_denied(self):
        self.assertEqual(pending_evidence(fixture()[:2] + fixture()[4:]),
                         {"colleague": ["analysis", "inventory"]})

    def test_all_reads_can_finish_in_any_order(self):
        self.assertEqual(pending_evidence(fixture()[::-1]), {})

    def test_empty_or_malformed_receipts_cannot_pass(self):
        self.assertTrue(pending_evidence([]))
        for bad in (None, {}, {"total": 0, "chats": []}, {"total": 2, "chats": [{}, {}]}):
            self.assertIn("inventory", pending_evidence([event("inventory", bad)])["teacher"])


if __name__ == "__main__":
    unittest.main()
