# LEGATUS guides

Every organization uses the same guides. Development builds use the set in `lamb-default/`. A release ships that single set at its stable version. Earlier releases keep their own copies and Git retains the history. Organization settings can change the model and language policy. They cannot select a different guide version.

The manifest records the version, required engine and hashes. The administrator can read the version, summary, changes and guide list from `ABOUT.md`. This document is for people and stays outside the model prompt. LAMB checks permissions, ownership and approvals in code whether or not a guide covers a command.

An upgrade ignores old organization selectors. A pending action keeps its exact command and approval text. After it is resolved, the next turn refreshes the guidance once. Existing conversations continue.

## Building and releasing

Run these commands from `backend/`. Verify the current set with `python -m lamb.aac.pack_build`. For authoring, use a checkout with the frontend locales.

- Begin a new version with `python -m lamb.aac.pack_build --start 2.2`, choosing a version newer than the one installed.
- After editing the guides, run `python -m lamb.aac.pack_build --bump --write` to update the beta version, glossary labels, catalog, guide list and hashes.
- Run the guide tests and JAP on this set.
- Optionally make a candidate with `python -m lamb.aac.pack_build --promote rc`. Promote the verified candidate or beta with `python -m lamb.aac.pack_build --promote stable`. The first promotion needs no previous stable release.

Promotion verifies the content before replacing the manifest. It never creates a second installed set.

## Guides that are missing

`python -m lamb.aac.unguided` lists, from the private session traces, the commands that ran
without a guide and how they ended. The ones that recur and succeed are the candidates for the
next guides.

An action awaiting confirmation counts once. When the teacher acts on it, its recorded outcome replaces the waiting count. The report distinguishes successful, failed, rejected, cancelled and interrupted operations. An interruption can leave the result unknown. Approved plans are observed step by step, with the same permissions as before. Skipped steps do not count as attempts.

The exploration events contain the command name, routing reason, pack version, outcome and, for queued actions, a random correlation ID. They exclude arguments, prompts, command results, approval tokens and user replies. Older entries without a correlation ID remain separate. The underlying full session traces remain private.
