"""A Library behind the Creator API, for the Moodle import tests. Keeps one copy of the same file, like the real one."""
import hashlib
import uuid

from lamb.aac.liteshell.http_client import APIResponseError
from lamb.aac.liteshell.shell import LiteShell

LIBRARY = '11111111-1111-4111-8111-111111111111'


def add_library(db, library_id=LIBRARY, name='Course readings', owner=7, organization=1, status='active'):
    db.libraries[library_id] = {'id': library_id, 'name': name, 'owner_user_id': owner,
                                'organization_id': organization, 'status': status}
    return library_id


class FakeLibrary:
    def __init__(self, db, *, before=None, after=None, conversion=lambda item: {'status': 'ready'}):
        self.db, self.before, self.after, self.conversion = db, before, after, conversion
        self.uploads, self.created, self.items, self.checks = [], [], {}, 0

    async def post(self, path, *, json=None, files=None, data=None):
        if path == '/creator/libraries':
            self.created.append(json)
            if self.before: self.before('create', len(self.created))
            if any(row['name'] == json['name'] for row in self.db.libraries.values()):
                raise APIResponseError(409, 'Library name already taken in this organization.')
            row = self.db.libraries[add_library(self.db, str(uuid.uuid4()), json['name'])]
            if self.after: self.after('create', len(self.created))
            return row
        library = path.split('/')[3]
        assert path == f'/creator/libraries/{library}/upload' and library in self.db.libraries
        self.uploads.append({'name': files['file'][0], 'bytes': files['file'][1], **data})
        if self.before: self.before('upload', len(self.uploads))
        key = library, hashlib.sha256(files['file'][1]).hexdigest()
        known = key in self.items
        item = self.items.setdefault(key, str(uuid.uuid4()))
        if self.after: self.after('upload', len(self.uploads))
        return {'item_id': item, 'job_id': 'job', 'already_present': known, 'title': data['title'], 'status': 'processing'}

    async def get(self, path, params=None):
        if path == '/creator/libraries':
            return {'libraries': list(self.db.libraries.values())}
        if path.endswith('/uses'):
            return {'knowledge_bases': ['Forest course'], 'others': 1}
        self.checks += 1
        return self.conversion(path.split('/')[5])

    @property
    def titles(self):
        return [upload['title'] for upload in self.uploads]


def shell_for(runtime, http):
    shell = LiteShell('', '', 'fixture', 1, user_id=7, moodle=runtime)
    shell._http_client = http
    return shell
