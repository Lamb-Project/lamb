"""Verify a forum destination and read back an uncertain delivery before retry."""


def post_forum(runtime, snap, record, token, key, params, target_client, *, confirmed):
    from .runtime import MoodleHTTPClient, verify_forum_target, deliver_forum

    snap["policy"].require_write("forum")
    if confirmed is not True:
        raise PermissionError("Moodle forum writes require explicit user confirmation")
    with MoodleHTTPClient(
        record["base_url"],
        token,
        functions=record.get("functions"),
        readonly=True,
        timeout=15,
    ) as raw:
        client = target_client(raw)
        verify_forum_target(
            client,
            key,
            params,
            owner_moodle_id=record["moodle_user_id"],
            context=runtime.context,
        )
        client.checkpoint()
    current = runtime.snapshot()
    if (
        current["generation"] != snap["generation"]
        or current["policy"] != snap["policy"]
    ):
        raise PermissionError("Moodle connection changed before write; nothing posted")

    def check(started):
        from .forum_delivery import find_message

        with MoodleHTTPClient(
            record["base_url"],
            token,
            functions=record.get("functions"),
            readonly=True,
            timeout=15,
        ) as reader:
            return find_message(
                target_client(reader), record, key, params, runtime.context, started
            )

    with MoodleHTTPClient(
        record["base_url"], token, functions=record.get("functions"), readonly=False
    ) as writer:
        return deliver_forum(
            runtime, writer, record, key, params, client.checkpoint, check=check
        )
