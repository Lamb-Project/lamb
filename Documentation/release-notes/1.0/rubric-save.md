# Rubric saves and generated previews

Creator retries a lost reply once using the same request number. This covers creating, copying and importing rubrics and generating a preview. An explicit retry in the same tab, workspace and login reuses the number for an unconfirmed save with unchanged content. Starting a new save after confirmation uses a new number.

The terminal and LEGATUS clients send the same `Idempotency-Key` UUID header and reuse it for a transport retry. Existing clients can omit the header. Each number belongs to an actor and operation. Changed content returns HTTP 409. A deleted rubric returns 410. A pending generation returns 409 with a retry delay. If the provider accepted a request but LAMB stopped before saving its draft, a retry with that number stays pending to avoid another charge.

Migration 60 adds short-lived creation receipts and a separate store for generated rubric previews. The receipt contains a content digest and the resulting ID. Drafts contain the generated rubric and its explanation. Neither store retains the input prompt or raw provider response. The regular storage sweep removes them after three days. Saved rubrics remain until their owner deletes them.
