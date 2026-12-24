"""Bound forum lookup and verify live membership before opening a single thread.

Session hints carry identifiers only. They never authorize a read or a write.
"""
from collections import deque
from dataclasses import dataclass

from moodle_cli.services.forum import Post
from .forum_traversal import discussion_page, has_warnings, positive_id

MAX_PAGES = 8
MAX_HINTS = 256
# Enrolment, instructor profile, contents, 8 pages, 1 thread and 2 final checks.
MAX_REQUESTS = 14
TARGET_SECONDS = 30
NO_TARGET = ('Could not verify the target in this instructor course. Read the intended thread with '
             'moodle forum posts DISCUSSION_ID --forum-id FORUM_ID first. '
             'If shown in news, also use --discussion-page PAGE.')


@dataclass(frozen=True)
class Target:
    course: int
    forum: int
    discussion: int
    page: int
    root: int
    order: int = 4


def _remember(context, key, identity, hint):
    rows = context.setdefault(key,{})
    identity = str(identity)
    rows.pop(identity,None)
    rows[identity] = hint
    while len(rows) > MAX_HINTS:
        rows.pop(next(iter(rows)))


def remember_listing(context,course,forum,rows):
    for row in rows:
        hint = {'course':course, 'forum':forum, 'discussion':row['discussion_id'], 'root':row['first_post_id']}
        _remember(context,'forum_discussions',hint['discussion'],hint)
        _remember(context,'forum_posts',hint['root'],hint)


def remember_evidence(context,rows):
    for row in rows:
        if row.get('type') not in (None,'post_fragment'):
            continue
        if not all(row.get(field) for field in ('course_id','forum_id','discussion_id','id')):
            continue
        hint = {'course':row['course_id'], 'forum':row['forum_id'], 'discussion':row['discussion_id'],
                'page':row.get('discussion_page'), 'order':1}
        _remember(context,'forum_discussions',hint['discussion'],hint)
        _remember(context,'forum_posts',row['id'],hint)


def forum_ids(modules):
    return list(dict.fromkeys(positive_id(m['instance']) for m in modules if m.get('modname')=='forum'))


def locate(client,course,forums,params,context):
    """Look up a discussion or a root post. Never look for a nested post by reading unrelated threads."""
    if client.readonly is not True:
        raise PermissionError(NO_TARGET)
    post = params.get('post_id')
    discussion = params.get('discussion_id')
    hint = context.get('forum_posts',{}).get(str(post)) if post is not None else None
    if not hint and discussion:
        hint = context.get('forum_discussions',{}).get(str(discussion))
    hint = hint or {}
    explicit = params.get('forum_id')
    if hint and (hint.get('course') != course or (discussion and hint.get('discussion') != discussion)
                 or (explicit and hint.get('forum') != explicit)):
        if post is not None:
            raise PermissionError(NO_TARGET)
        hint = {}  # A new read with an explicit target may refresh an obsolete hint.
    discussion = discussion or hint.get('discussion')
    forum = explicit or hint.get('forum')
    if forum is not None and forum not in forums:
        raise PermissionError(NO_TARGET)
    # A deliberate read with --forum-id can find a moved page and refresh a stale hint.
    start = params.get('discussion_page',None if explicit and post is None else hint.get('page'))
    if start is not None and (not forum or type(start) is not int or not 0 <= start <= 9999):
        raise PermissionError(NO_TARGET)
    if not discussion and not post:
        raise PermissionError(NO_TARGET)
    queue = deque((fid,start or 0) for fid in ([forum] if forum else forums)[:MAX_PAGES])
    visited = set()
    for _ in range(MAX_PAGES):
        if not queue:
            break
        fid,page = queue.popleft()
        order = 1 if hint.get('order') == 1 or params.get('discussion_page') is not None else 4
        rows,warned = discussion_page(client,fid,page,order=order)
        ids = {(fid,row[0]) for row in rows}
        if len(ids)!=len(rows) or ids & visited or warned:
            continue
        visited.update(ids)
        found = [(did,root) for did,root,_ in rows
                 if (did==discussion if discussion else root==post)]
        if len(found)>1:
            raise PermissionError(NO_TARGET)
        if found:
            did,root = found[0]
            if post is not None and hint.get('root',root) != root:
                raise PermissionError(NO_TARGET)
            return Target(course,fid,did,page,root,order)
        if rows and start is None:
            queue.append((fid,page+1))
    raise PermissionError(NO_TARGET)


def thread(client,target,*,parent=None):
    """Read the selected discussion once. Recheck that its page still gives the same parent forum."""
    if client.readonly is not True:
        raise PermissionError(NO_TARGET)
    data = client.call('mod_forum_get_discussion_posts',discussionid=target.discussion)
    if not isinstance(data,dict) or not isinstance(data.get('posts'),list) or has_warnings(data):
        raise PermissionError(NO_TARGET)
    posts = {}
    for row in data['posts']:
        identity = positive_id(row['id'])
        if (identity in posts or positive_id(row['discussionid']) != target.discussion
                or positive_id(row.get('forumid',target.forum)) != target.forum
                or positive_id(row.get('courseid',target.course)) != target.course):
            raise PermissionError(NO_TARGET)
        posts[identity]=row
    def unavailable(row):
        return any(row.get(k) in (True,1,'1') for k in ('deleted','isdeleted'))
    if target.root not in posts or unavailable(posts[target.root]):
        raise PermissionError(NO_TARGET)
    if parent is not None:
        row = posts.get(parent)
        if (not row or unavailable(row) or row.get('canreply') in (False,0,'0')
                or not isinstance(row.get('capabilities',{}),dict)
                or row.get('capabilities',{}).get('reply') in (False,0,'0')):
            raise PermissionError(NO_TARGET)
    fresh,warned = discussion_page(client,target.forum,target.page,order=target.order,
                                   reply_to=target.discussion if parent is not None else None)
    if warned or [(did,root) for did,root,_ in fresh if did==target.discussion] != [(target.discussion,target.root)]:
        raise PermissionError(NO_TARGET)
    if parent is not None:
        return list(posts.values())
    return [Post(**row).model_dump(mode='json') for row in posts.values() if not unavailable(row)]


def read_posts(client,course,modules,params,context):
    target = locate(client,course,forum_ids(modules),params,context)
    posts = thread(client,target)
    hint = vars(target).copy()
    _remember(context,'forum_discussions',target.discussion,hint)
    for post in posts:
        _remember(context,'forum_posts',post['id'],hint)
    return posts
