"""Reconcile explicit WebUI read grants against LAMB publications in an offline snapshot."""

import json
import re


def import_passwords(source, target, p, source_id, accounts, apply, counts):
    """Restore a reviewed, existing password login once. Never change roles or providers."""
    for historical_id, native_id in accounts.items():
        receipt = target.execute(
            f"SELECT source_id,source_user,account_id FROM {p}chat_password_imports "
            "WHERE (source_id=? AND source_user=?) OR account_id=?",
            (source_id, historical_id, native_id),
        ).fetchall()
        if receipt:
            matches = len(receipt) == 1 and tuple(receipt[0]) == (
                source_id,
                historical_id,
                native_id,
            )
            counts[
                "passwords_already_imported"
                if matches
                else "review_password_binding_changed"
            ] += 1
            continue
        account = target.execute(
            f"SELECT user_email,auth_provider,enabled,password_hash,lti_user_id FROM {p}Creator_users WHERE id=?",
            (native_id,),
        ).fetchone()
        if (
            not account
            or account["auth_provider"] != "password"
            or account["enabled"] != 1
            or account["lti_user_id"]
        ):
            counts["review_password_ineligible"] += 1
            continue
        if account["password_hash"]:
            counts["passwords_already_native"] += 1
            continue
        records = source.execute(
            "SELECT a.password FROM auth a JOIN user u ON a.id=u.id AND a.email=u.email "
            "WHERE a.id=? AND a.email=? AND a.active=1 AND u.role IN ('user','admin')",
            (historical_id, account["user_email"]),
        ).fetchall()
        if len(records) != 1 or not re.fullmatch(
            r"\$2[aby]\$(?:0[4-9]|1[0-6])\$[./A-Za-z0-9]{53}", records[0][0] or ""
        ):
            counts["review_password_source"] += 1
            continue
        if apply:
            target.execute(
                f"UPDATE {p}Creator_users SET password_hash=? WHERE id=?",
                (records[0][0], native_id),
            )
            target.execute(
                f"INSERT INTO {p}chat_password_imports VALUES (?,?,?)",
                (source_id, historical_id, native_id),
            )
        counts["passwords_imported" if apply else "passwords_would_import"] += 1


def grant_import(source, target, p, source_id, accounts, apply, counts):
    tables = {
        row[0]
        for row in source.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if not {"user", "group", "model"} <= tables:
        return
    publications = target.execute(f"""SELECT a.id,a.owner,a.organization_id,pub.group_id,pub.group_name
        FROM {p}assistant_publish pub JOIN {p}assistants a ON a.id=pub.assistant_id""")
    for publication in publications:
        aid = publication["id"]
        model = source.execute(
            "SELECT access_control FROM model WHERE id=?", (f"lamb_assistant.{aid}",)
        ).fetchone()
        if not model:
            counts["review_missing_publication_model"] += 1
            continue
        try:
            acl = json.loads(model[0]) if model[0] is not None else {}
            read = (acl or {}).get("read") or {}
            explicit_users = set(read.get("user_ids") or [])
            allowed_groups = set(read.get("group_ids") or [])
        except (ValueError, TypeError, AttributeError):
            counts["review_invalid_model_acl"] += 1
            continue
        groups = source.execute(
            'SELECT id,name,user_ids FROM "group" WHERE id=? OR name IN (?,?)',
            (
                publication["group_id"],
                publication["group_id"],
                publication["group_name"],
            ),
        ).fetchall()
        authorized = [g for g in groups if g["id"] in allowed_groups]
        if len(authorized) > 1:
            counts["review_ambiguous_publication_group"] += 1
            continue
        if allowed_groups and not authorized:
            counts["review_unmatched_publication_group"] += 1
        if authorized:
            try:
                members = json.loads(authorized[0]["user_ids"] or "[]")
                if not isinstance(members, list) or any(
                    not isinstance(value, str) for value in members
                ):
                    raise ValueError()
                explicit_users.update(members)
            except (TypeError, ValueError):
                counts["review_invalid_group_membership"] += 1
                continue
        # Other groups may be LTI activities and must not become direct user grants.
        if allowed_groups - {g["id"] for g in authorized}:
            counts["additional_model_groups"] += 1
        for uid in sorted(explicit_users):
            user = source.execute(
                "SELECT id,email FROM user WHERE id=?", (uid,)
            ).fetchone()
            if not user:
                counts["review_missing_group_user"] += 1
                continue
            if user["email"] == publication["owner"]:
                counts["owner_memberships"] += 1
                continue
            account = target.execute(
                f"SELECT id,organization_id,user_email FROM {p}Creator_users WHERE id=?",
                (accounts.get(uid),),
            ).fetchone()
            if (
                not account
                or account["organization_id"] != publication["organization_id"]
                or account["user_email"] != user["email"]
            ):
                counts["review_direct_account_binding"] += 1
                continue
            prior = target.execute(
                f"SELECT account_id FROM {p}chat_grant_imports WHERE source_id=? AND assistant_id=? AND source_user=?",
                (source_id, aid, uid),
            ).fetchone()
            if prior:
                counts[
                    "grants_already_imported"
                    if prior[0] == account["id"]
                    else "review_changed_grant_binding"
                ] += 1
                continue
            if apply:
                target.execute(
                    f"INSERT OR IGNORE INTO {p}assistant_chat_grants VALUES (?,?)",
                    (aid, account["id"]),
                )
                target.execute(
                    f"INSERT INTO {p}chat_grant_imports VALUES (?,?,?,?)",
                    (source_id, aid, uid, account["id"]),
                )
            counts["grants_imported" if apply else "grants_would_import"] += 1


def publication_member(source, target, p, row, aid, binding, apply):
    """A reviewed historical resource/subject mapping, corroborated by both stores."""
    from lamb.native_chat import publication_activity, pack
    import hashlib

    if not isinstance(binding, dict):
        raise ValueError("invalid_publication_binding")
    required = ("publication", "subject", "resource", "installation")
    if (
        any(not isinstance(binding.get(k), str) or not binding[k] for k in required)
        or type(binding.get("legacy_id")) is not int
    ):
        raise ValueError("invalid_publication_binding")
    if row["user_id"] != binding.get("webui_user"):
        raise ValueError("publication_origin_mismatch")
    old = source.execute(
        "SELECT id,email FROM user WHERE id=?", (row["user_id"],)
    ).fetchone()
    legacy = target.execute(
        f"SELECT * FROM {p}lti_users WHERE id=? AND assistant_id=?",
        (binding["legacy_id"], aid),
    ).fetchone()
    pub = target.execute(
        f"""SELECT s.id,s.organization_id,s.owner,s.name FROM {p}assistant_publish pub
        JOIN {p}assistants s ON s.id=pub.assistant_id WHERE pub.oauth_consumer_name=? AND s.id=?""",
        (binding["publication"], aid),
    ).fetchone()
    if not (
        old
        and legacy
        and pub
        and old["email"] == legacy["user_email"]
        and legacy["assistant_owner"] == pub["owner"]
        and binding["publication"] in (legacy["lti_context_id"], legacy["lti_app_id"])
    ):
        raise ValueError("unverified_publication_binding")
    activity = publication_activity(
        target,
        p,
        pub,
        binding["publication"],
        binding["installation"],
        binding["resource"],
        create=apply,
    )
    participant = None
    if activity:
        candidates = target.execute(
            f"SELECT id FROM {p}lti_activity_users WHERE activity_id=? AND lms_user_id=?",
            (activity, binding["subject"]),
        ).fetchall()
        if len(candidates) > 1:
            raise ValueError("ambiguous_publication_participant")
        if candidates:
            participant = candidates[0][0]
        elif apply:
            address = (
                hashlib.sha256(
                    pack([activity, binding["subject"]]).encode()
                ).hexdigest()
                + "@lti.invalid"
            )
            participant = target.execute(
                f"""INSERT INTO {p}lti_activity_users
                (activity_id,user_email,user_name,user_display_name,lms_user_id,is_instructor,access_count,created_at)
                VALUES (?,?,?,?,?,0,0,?)""",
                (
                    activity,
                    address,
                    legacy["user_name"],
                    legacy["user_display_name"],
                    binding["subject"],
                    row["created_at"],
                ),
            ).lastrowid
    return {
        "id": participant,
        "activity_id": activity,
        "organization_id": pub["organization_id"],
    }
