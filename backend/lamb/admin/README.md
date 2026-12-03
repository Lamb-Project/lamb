# Administrative proposals

The standalone CLI and LEGATUS use `/creator/admin/control` to discover scoped settings, read explicit nonsecret projections, prepare exact changes and link to authenticated human forms. Preparing a proposal does not update an organization.

## Available operations

| Area | Through LEGATUS or the CLI |
|---|---|
| Creator API access | Read and propose the organization permission |
| Moodle | Read and propose enablement, base URL, access mode, write groups and grade-write policy |
| Providers and models | Read and propose provider enablement, model lists and model defaults |
| Assistant defaults | Read and propose connector, model, prompts, retrieval processor and passage count |
| LEGATUS | Read and propose provider/model, utility provider/model, pack line and development mode |
| Organization limits and feature flags | Read and propose in installation-admin mode; declared limits do not establish enforcement |
| Credentials, enrollment, members, sharing, activities, LMS access, student LLM access, advanced defaults, remaining LEGATUS settings, organization lifecycle, role assignment, LTI registrations and costs | Open the appropriate existing human form |

`admin menu` returns every supported field, its type and authority, plus the human-form catalog. Unknown fields, configuration paths and arbitrary HTTP commands are refused. Provider keys, passwords, signup keys, creator codes, personal keys and raw organization configuration are never part of these responses. Existing standalone `org` and `user` commands remain separate human tools and are not added to LEGATUS.

## Context and approval

The admin and org-admin pages can open a dedicated conversation. LEGATUS can also use `lamb admin mode admin [--org SLUG]` or `lamb admin mode org-admin [--org SLUG]`. Mode selects context; current database roles and membership still determine authority. Installation mode requires an explicit target for an organization change. `lamb admin mode creator` ends the administrative context. Administrative mode limits tools to the administrative family, documentation and session naming.

Every proposal stores the complete before/after differences and target for ten minutes. Human browser review supplies a five-minute, single-use nonce and requires acknowledgment of every field. The in-app confirmation controller can execute a proposal only after the human approves that exact pending review in its originating conversation. No model-callable approve command exists. Auto mode, task grants and custom automatic policies cannot bypass the review.

Approval revalidates the actor, organization, immutable proposal digest, expiry and full configuration revision in the same SQLite transaction as the write and proposal consumption. Concurrent changes, including credential changes made in older forms, invalidate the review. Repeat execution is refused. Rejection changes no organization settings. A receipt can be read with `admin change ID`; receipts remain subject to current authorization.

Migration 39 adds the proposal table. References cascade when an actor or organization is deleted, so proposal history does not prevent existing deletion workflows. Receipts otherwise remain stored; a retention policy is separate follow-up work. Old administration endpoints retain their existing human workflow. This feature does not implement bulk credential rotation or replace the full administration navigation.

## Secret boundary

`admin form providers` returns a link. The human enters credentials in that form, outside the conversation. The standalone CLI's `--open` opens the browser. The internal agent HTTP client is marked in the ASGI request scope, independently of HTTP headers, and is refused access to browser review, approval and rejection routes. Review nonces are not returned by agent-readable proposal endpoints or written to browser storage.

## Verification

`tests/test_admin_changes.py` exercises SQLite authorization, all seven settings areas, atomic approval, concurrent updates, replay, expiry, safe projection and lifecycle cleanup. `test_admin_api.py` tests the real HTTP service and agent transport boundary. `test_admin_agent.py` drives the real shell and human confirmation loop. `test_admin_session.py` verifies the actual conversation-creation route. CLI tests live in `lamb-cli/tests/test_admin.py`.

Tests use synthetic data and mocked model responses. They do not constitute a live model acceptance campaign or authorize a deployment.
