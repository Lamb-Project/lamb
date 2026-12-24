### Image generation retired (#737)

LAMB no longer generates images. Removed the Gemini image connector, its image reader, school settings, Creator grants, generation switches, CLI and LiteShell options, guide entry, diagnostic script and Google generation dependencies. Vision remains available to read images. Old images keep their URLs.

Existing image assistants say “Image generation is not available”. Their owners can choose a text model to use them again. LAMB never makes that choice for them.

Migration 59 clears the old Google image provider settings, including stored keys, from organization setups and removes Creator image grants. LAMB now ignores `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_MODELS`, `GEMINI_DEFAULT_MODEL`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `VERTEX_PROJECT_ID`, `VERTEX_LOCATION` and `VERTEX_ENABLED`. Administrators can remove them from deployment files.
