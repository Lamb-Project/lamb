"""Read back an interrupted delivery before retrying the exact approved message once."""
from html.parser import HTMLParser
import hashlib
import json
import logging
import time

from moodle_cli.client.exceptions import MoodleAPIError

from lamb.private_storage import atomic_json, file_lock
from . import forum_records
from .client import MoodleRefused
from .policy import canonical_base_url
from .storage import private_root
from .writes import verify_forum_target, write_forum
from .forum_activity import PAGE_SIZE
from .forum_traversal import has_warnings, positive_id

logger = logging.getLogger(__name__)
RECHECK_SECONDS = 3
CLOCK_MARGIN = 300  # The LMS clock can trail this server.
UNCERTAIN = (
    "Moodle may already have published this message. Check the course forum or choose Check again "
    "with the same message and destination. Nothing else was sent after the inconclusive check."
)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag in {'br', 'div', 'p', 'li', 'tr'}:
            self.parts.append(' ')


def plain(value):
    if not isinstance(value, str):
        raise ValueError(UNCERTAIN)
    parser = _Text()
    parser.feed(value)
    parser.close()
    return ' '.join(''.join(parser.parts).split())


def recent_discussions(client, forum, started):
    """Stop only beyond the attempt time on an unpinned row or a complete final page."""
    seen = set()
    for page in range(8):
        result = client.call('mod_forum_get_forum_discussions', forumid=forum, page=page,
                             perpage=PAGE_SIZE, sortorder=3)
        rows = result['discussions']
        if has_warnings(result) or not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise ValueError(UNCERTAIN)
        past = False
        for row in rows:
            identity = positive_id(row['discussion'])
            if identity in seen or positive_id(row.get('forum', forum)) != forum:
                raise ValueError(UNCERTAIN)
            seen.add(identity)
            if positive_id(row['created']) < started:
                past |= (row.get('pinned') in (False, 0, '0') and
                         row.get('starred', False) in (False, 0, '0'))
            else:
                yield row
        if past or not rows:
            return
    raise ValueError(UNCERTAIN)


def find_message(client, record, key, params, context, started):
    owner = positive_id(record['moodle_user_id'])
    verified = verify_forum_target(client, key, params, owner_moodle_id=owner, context=context)
    reply = key == 'forum.reply'
    if reply:
        target, rows = verified
    else:
        rows = recent_discussions(client, params['forum_id'], started - CLOCK_MARGIN)
    matches = []
    subject, body = plain(params['subject']), plain(params['message'])
    if not body:
        raise ValueError(UNCERTAIN)
    for row in rows:
        if reply:
            if row['id'] == target.root:
                # The root cannot be a reply. Missing metadata still prevents proof of absence.
                positive_id(row['timecreated'])
                continue
            if positive_id(row['parentid']) != params['post_id'] or positive_id(row['timecreated']) < started - CLOCK_MARGIN:
                continue
            author, stamp = row['author']['id'], positive_id(row['timecreated'])
        else:
            author, stamp = row['userid'], positive_id(row['created'])
        if positive_id(author) != owner:
            continue
        if stamp < started:
            if plain(row['subject']) == subject and plain(row['message']) == body:
                raise ValueError(UNCERTAIN)  # Earlier copy, or this one on a slower clock.
            continue
        if any(row.get(k) in (True, 1, '1') for k in ('deleted', 'isdeleted', 'isprivatereply')):
            raise ValueError(UNCERTAIN)
        if plain(row['subject']) != subject or plain(row['message']) != body:
            # Even a slightly edited same-author message makes a resend unsafe.
            raise ValueError(UNCERTAIN)
        discussion = target.discussion if reply else positive_id(row['discussion'])
        post = positive_id(row['id'])
        link = f"{canonical_base_url(record['base_url']).rstrip('/')}/mod/forum/discuss.php?d={discussion}#p{post}"
        target_ids = ({'post_id': post, 'parent_post_id': params['post_id']} if reply
                      else {'discussion_id': discussion, 'forum_id': params['forum_id']})
        matches.append({**target_ids, 'posted': True, 'url': link, 'verified': True})
    if len(matches) > 1:
        raise ValueError(UNCERTAIN)
    return matches[0] if matches else None


def delivery_name(record, course, key, params):
    # Pagination, hints about the thread and the token generation are not
    # part of a forum post. The same teacher can reconnect to the same site.
    target = params["forum_id"] if key == "forum.post" else params["post_id"]
    fields = [canonical_base_url(record["base_url"]), int(record["moodle_user_id"]),
              int(course), key, int(target), params["subject"], params["message"]]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()


class Deliveries:
    """One private file per owner, containing only outstanding fingerprints and times."""

    def __init__(self, runtime):
        self.folder = forum_records.folder(runtime.cache_root or private_root(), runtime.store.organization_id,
                                           runtime.store.owner_id)
        self.path = self.folder / "pending.json"

    def update(self, identity, *, reserve):
        with file_lock(self.folder):
            pending = forum_records.pending(self.path)
            if reserve:
                if identity in pending:
                    return pending[identity], True
                if len(pending) >= forum_records.MAX_OUTCOMES:
                    raise ValueError("Review outstanding Moodle posts before posting another message")
                pending[identity] = int(time.time())
            else:
                pending.pop(identity, None)
            atomic_json(self.path, pending)
            if reserve:
                return pending[identity], False

    def complete(self, identity):
        try:
            self.update(identity, reserve=False)
        except (ValueError, OSError):
            # The acknowledgement is still valid. Keep the durable warning
            # if its cleanup fails, rather than inviting another send.
            logger.warning("Could not clear a Moodle forum delivery record")


def deliver(runtime, client, record, key, params, checkpoint, *, check=None):
    identity = delivery_name(record, runtime.context["course_id"], key, params)
    records = Deliveries(runtime)
    # A worker may die with pending.json on disk. A live worker owns this separate
    # nonblocking lock throughout verification, so two sessions cannot both retry.
    with file_lock(records.folder / 'sending', blocking=False):
        started, previous = records.update(identity, reserve=True)
        for retry in (False, True):
            try:
                checkpoint()
            except Exception:
                if not previous and not retry:
                    records.complete(identity)
                raise
            if retry:
                try:
                    if check is None:
                        raise ValueError(UNCERTAIN)
                    found = check(started)
                    if found is None:
                        time.sleep(RECHECK_SECONDS)
                        found = check(started)
                    if found is not None:
                        records.complete(identity)
                        return found
                    checkpoint()
                except Exception:
                    raise ValueError(UNCERTAIN) from None
            elif previous:
                continue
            try:
                result = write_forum(client, key, params)
                value = result["discussion_id" if key == "forum.post" else "post_id"]
                if type(value) is not int or value <= 0:
                    raise ValueError("No Moodle post ID")
            except MoodleRefused:
                if not retry:  # Refusing the resend says nothing about the unconfirmed first copy.
                    records.complete(identity)
                raise
            except MoodleAPIError as exc:
                if exc.error_code in ("invalidparameter", "invalidtoken", "requireloginerror"):
                    if not retry:
                        records.complete(identity)
                    raise ValueError("Moodle rejected this request. Check the message and connection before approving again.") from None
            except Exception:
                pass  # The response may have been lost after the write.
            else:
                records.complete(identity)
                return result
        # The retry itself lost its reply. Read once more, never send a third copy.
        try:
            found = check(started)
        except Exception:
            found = None
        if found is not None:
            records.complete(identity)
            return found
        raise ValueError(UNCERTAIN)
