### Organization settings (#738)

Removed the unused monthly token, assistant count, per-user assistant count and storage settings from defaults, administration and exports. The old `RAG_ENABLED`, `MCP_ENABLED` and `LTI_PUBLISHING_ENABLED` variables are ignored. Existing configurations need no migration.

Sharing, signup, API access, Teams and upload controls remain available. Assistant budgets, LLM Access allowances, file size limits and Library import limits still apply.
