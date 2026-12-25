### Image generation retired (#737)

LAMB no longer generates images. Removed the Gemini image connector, its image reader, school settings, Creator grants, generation switches, CLI and LiteShell options, guide entry, diagnostic script and Google generation dependencies. Vision remains available to read images. Old images keep their URLs.

Migration 61 removes assistants that used the `banana_img` connector, including their publications, activity assignments, shares and key access. It deletes unused assistants and marks those with chat or usage history as deleted so those records survive. Existing classroom conversations become read-only. LAMB never substitutes a text model.

Migration 59 clears the old Google image provider settings, including stored keys, from organization setups and removes Creator image grants. LAMB now ignores `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_MODELS`, `GEMINI_DEFAULT_MODEL`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `VERTEX_PROJECT_ID`, `VERTEX_LOCATION` and `VERTEX_ENABLED`. Administrators can remove them from deployment files.
