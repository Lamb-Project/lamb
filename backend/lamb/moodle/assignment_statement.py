"""Read the two instructor-visible text fields of one verified assignment.

The pinned moodle-cli Assignment projection drops these fields. Read the
same course-scoped service and expose only a matched assignment. Moodle
can withhold either part, including until submissions open. The instructor
must compare what was returned with the brief the students received.
"""
import re

from .html_document import convert_html


# Do not let a protected file link printed as body text enter a model request.
_PROTECTED = re.compile(r'(?:/tokenpluginfile\.php/|[?&](?:amp;)?(?:wstoken|token|access_token|sesskey|password|secret)=)', re.I)


def _field(row, name):
    if name not in row:
        return {'status': 'not_returned'}
    value = row[name]
    if not isinstance(value, str):
        return {'status': 'unreadable'}
    if not value.strip():
        return {'status': 'empty'}
    if len(value.encode('utf-8')) > 256 * 1024:
        return {'status': 'too_large'}
    if row.get(name + 'format') == 2:  # Moodle FORMAT_PLAIN
        text, losses, representation = value, {}, 'plain'
    else:
        try:
            text, losses = convert_html(value, '', include_links=False)
        except ValueError:
            return {'status': 'no_readable_text'}
        text, representation = text.rstrip('\n'), 'converted_text'
    if _PROTECTED.search(text.replace('\\', '')):
        return {'status': 'protected_link_in_text'}
    return {'status': 'available', 'representation': representation, 'text': text,
            'omissions_or_changes': {k: v for k, v in losses.items() if v}}


def read_statement(client, course_id, assign_id, cmid):
    if client.readonly is not True:
        raise PermissionError('Assignment statements require a read-only Moodle client')
    data = client.call('mod_assign_get_assignments', courseids=[course_id])
    courses = [c for c in data.get('courses', []) if c.get('id') == course_id]
    if len(courses) != 1:
        raise PermissionError('Moodle did not verify the selected course')
    rows = [a for a in courses[0].get('assignments', []) if a.get('id') == assign_id]
    if len(rows) != 1 or rows[0].get('course') != course_id or rows[0].get('cmid') != cmid:
        raise PermissionError('Moodle did not confirm the selected assignment and module')
    row = rows[0]
    return {
        'course_id': course_id, 'assignment_id': assign_id, 'course_module_id': cmid,
        'description': _field(row, 'intro'), 'activity_instructions': _field(row, 'activity'),
        'omitted_files': {key: len(row[key]) if isinstance(row.get(key), list) else None
                          for key in ('introfiles', 'introattachments', 'activityattachments')},
        'warnings_present': bool(data.get('warnings')),
        'teacher_confirmation_required': True,
        'scope': ('Only text visible to this instructor. Absence does not prove a field or attachment is empty. '
                  'Formatting may change. Images, files and link targets are excluded. Show the teacher both '
                  'parts and the omissions. Obtain the exact statement students received before saving it.'),
    }
