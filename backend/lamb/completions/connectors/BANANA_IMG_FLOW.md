# Gemini image requests in LAMB 0.9

The connector ID in a saved assistant is `banana_img`. Its organization holds the model catalog and API key under `setups.default.providers.google`.

1. The completion resolver checks that the image connector is enabled. It keeps a requested model from the organization's list or selects that same provider's configured image default. A missing key, disabled provider or unavailable image model stops the image request.
2. The connector looks up the active owner and the organization's saved settings. It takes the prompt from the last user message. A message that mentions a title is still a normal request. Explicit compatibility tasks are handled by the shared [task router](../task_routing.py) before connector execution.
3. For an edit, the SDK receives the supplied picture parts and the prompt together. An unreadable picture stops the request. The client can report the failure without receiving provider details.
4. The connector saves generated pictures to the owner's image directory. It returns Markdown links in the chat completion and reports the usage supplied by Google. Stream clients receive a content event, a stop event and the end marker. A provider failure never becomes an assistant answer.

See [implementation and verification](BANANA_IMG_IMPLEMENTATION.md) for the formats, public links and offline checks.
