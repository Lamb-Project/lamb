"""Curated writes, with lineage resolved using a separate read-only client."""
from moodle_cli.services.course import CourseService
from moodle_cli.services.forum import ForumService
from .scope import MoodleScope
from .forum_targets import forum_ids, locate, thread, NO_TARGET

FORUM_WRITES = frozenset({'forum.post', 'forum.reply'})


def verify_forum_target(client, key, params, *, owner_moodle_id, context):
    course = context.get('course_id')
    if not course:
        raise PermissionError('Select an instructor course before posting')
    course = MoodleScope(client,owner_moodle_id).require_teacher(course)
    def live_forums():
        contents = CourseService(client).get_contents(course)
        return forum_ids(m for section in contents for m in section.modules)

    forums = live_forums()
    if key=='forum.post' and params['forum_id'] in forums:
        return
    if key=='forum.reply':
        target = locate(client,course,forums,params,context)
        posts = thread(client,target,parent=params['post_id'])
        if context.get('course_id')==course and target.forum in live_forums():
            return target, posts
    raise PermissionError(NO_TARGET)


def write_forum(client, key, params):
    service = ForumService(client)
    if key == 'forum.post':
        result = service.add_discussion(params['forum_id'], params['subject'], params['message'])
        return {'discussion_id': result, 'forum_id': params['forum_id'], 'posted': True}
    if key == 'forum.reply':
        result = service.reply_to_post(params['post_id'], params['subject'], params['message'])
        return {'post_id': result, 'parent_post_id': params['post_id'], 'posted': True}
    raise PermissionError('Unsupported Moodle write')
