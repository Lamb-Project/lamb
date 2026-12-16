# Knowledge packs

A knowledge pack is the guidance LAMB LEGATUS works with: its persona, its vocabulary in four
languages and its guides (workflow recipes). A pack is advice. What a person may do is decided
by LAMB (role, ownership, approvals), and a command LAMB supports runs whether or not a guide
covers it.

## Lines, not versions

An organization follows a **line**, never an exact version. `lines.yaml` names the pack each
line holds:

| Line | What it is | Who sees it |
|---|---|---|
| `stable` | The pack shipped with this LAMB version | Everyone by default |
| `legacy` | The stable packs of the two previous LAMB versions | Organizations in development mode, when installed |
| `rc` | One release candidate, or none | Organizations in development mode |
| `beta` | The pack being written, or none | Organizations in development mode |

With development mode off, an organization follows stable. An older setting for a previous
version uses stable until an administrator enables development mode and selects that line.
In development mode a selected line can temporarily be empty. It stays visible with the
active stable version, so the administrator can keep it or choose another line.

At most five packs are installed. A new beta replaces the previous beta and a new candidate
replaces the previous candidate; git keeps their history. An empty line follows `stable`.

## Layout

- `lines.yaml`: which version each line holds. Change it with the build commands, not by hand.
- `lamb-default/`: the workspace, where the beta is written.
- `releases/lamb-default/<version>/`: the frozen packs (stable, legacy, rc). Their content is
  verified against the hashes in their manifest every time they are loaded.
- `ABOUT.md` in each pack: what the version is for and what changed, shown to organization
  administrators with its `summary` line. It is written for people, is never sent to the
  model and is the one file outside the content hashes. Its guide list is generated.

## Commands

Run from `backend/`:

```sh
python -m lamb.aac.pack_build                    # check the workspace and every installed pack
python -m lamb.aac.pack_build --write            # regenerate glossaries, guide list and hashes
python -m lamb.aac.pack_build --start 2.1        # begin a version: the workspace becomes 2.1-beta.1
python -m lamb.aac.pack_build --bump             # a new beta replaces the previous one
python -m lamb.aac.pack_build --promote rc       # the beta becomes the release candidate
python -m lamb.aac.pack_build --promote stable   # the candidate becomes stable; the old stable becomes legacy
```

Stable packs are numbered with two numbers (`2.0`, `2.1`), pre-releases as `2.0-beta.4` and
`2.0-rc.1`. The stable pack changes with a LAMB release. `--write` needs the frontend locale
files and the knowledge-base plugin sources of the repository checkout.

## Guides that are missing

`python -m lamb.aac.unguided` lists, from the private session traces, the commands that ran
without a guide and how they ended. The ones that recur and succeed are the candidates for the
next guides.

An action awaiting confirmation counts once. When the teacher acts on it, its recorded outcome replaces the waiting count. The report distinguishes successful, failed, rejected, cancelled and interrupted operations. An interruption can leave the result unknown. Approved plans are observed step by step, with the same permissions as before. Skipped steps do not count as attempts.

The exploration events contain the command name, routing reason, pack version, outcome and, for queued actions, a random correlation ID. They exclude arguments, prompts, command results, approval tokens and user replies. Older entries without a correlation ID remain separate. The underlying full session traces remain private.

## What happens during promotion

Run workspace edits and promotion as separate commands. Promotion checks a complete staged copy, including the hashes, guide references, capability catalog and routing of the exact candidate. Editing a newer beta cannot mask a broken release candidate.

The new release is installed before `lines.yaml` changes. That manifest is replaced in one rename. Only then are superseded releases moved aside. A failed publication restores the previous files. If the disk also refuses a restoring move, the command keeps `.pack-promotion/` with the original manifest and any displaced releases. A second promotion stops while that directory exists.

After an interruption, inspect the installed `lines.yaml`, the retained `.pack-promotion/original.yaml` and the directories under `releases/lamb-default/` and `.pack-promotion/previous/`. Retain the recovery copy until the selected manifest and release directories agree and `python -m lamb.aac.pack_build` passes. Move the recovery directory outside the pack root for archival before the next promotion.

## What an organization follows

When an organization follows an empty line, new sessions use the stable version. The original choice remains saved. For example, after a release candidate becomes stable, an organization following RC uses stable until the next candidate appears. Changing other settings leaves that choice intact. Turning off development mode returns a beta or RC selection to stable.

The settings API returns `pack_resolution` separately from editable settings. It names the requested line, effective line, effective version and reason for a fallback. Only an empty line causes a fallback. If an installed pack fails verification, the API reports the error and leaves the effective version empty.
