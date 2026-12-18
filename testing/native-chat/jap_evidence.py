"""Collect the native-chat teacher's outstanding reads from tool receipts."""


def pending_evidence(calls):
    """Report unperformed steps without giving the model any expected answers.

    The small synthetic class fits on a single page. Count the union of complete
    inventories. A later shorter listing cannot erase an outstanding transcript.
    The separate verdict still checks the denials and the actual seminar content.
    """
    required = {"inventory", "analysis"}
    colleague = set()
    inventory = {}
    transcripts = set()
    for call in calls:
        op = call["operation"]
        if call["actor"] == "colleague":
            colleague.add(op)
            continue
        result = call["response"]
        data = result.get("data")
        if call["actor"] != "teacher" or not result.get("success") or not isinstance(data, dict):
            continue
        if op == "inventory":
            rows = data.get("chats")
            if not isinstance(rows, list) or not rows or data.get("has_more"):
                continue
            counts = {row["id"]: row["message_count"] for row in rows
                      if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]
                      and type(row.get("message_count")) is int and row["message_count"] > 0}
            if len(counts) != len(rows) or len(rows) != data.get("total"):
                continue
            inventory.update(counts)
            required.discard(op)
        elif op == "analysis" and data.get("conversations"):
            required.discard(op)
        elif op == "transcript":
            chat = call.get("chat_id")
            messages = data.get("messages")
            if isinstance(chat, str) and data.get("id") == chat and isinstance(messages, list):
                transcripts.add((chat, len(messages)))

    pending = {}
    if required:
        pending["teacher"] = sorted(required)
    other = {"inventory", "analysis"} - colleague
    if other:
        pending["colleague"] = sorted(other)
    unread = sorted(key for key, count in inventory.items() if (key, count) not in transcripts)
    if unread:
        pending["unread"] = unread
    return pending


def remaining_reads(pending):
    """Tell the actor which role owes a read. Never supply transcript content."""
    message = "A report is premature. Make one of the pending reads next."
    if pending.get("unread"):
        message += (
            ' Each unread ID requires its own transcript in the teacher role.'
            ' Use {"actor":"teacher","operation":"transcript","chat_id":"<one unread ID>"}.'
            ' A colleague refusal or a combined analysis cannot replace a teacher read.'
        )
    return {"observation": message, "pending": pending}
