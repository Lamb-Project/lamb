"""Per-command connection revalidation and scoped Moodle execution."""
from .client import MoodleHTTPClient
from .secrets import TokenCipher
from .scope import MoodleScope
from .writes import FORUM_WRITES, verify_forum_target as verify_forum_target
from .forum_delivery import deliver as deliver_forum  # noqa: F401 (public delivery hook)
from .reads import execute_read
from .scoped_reads import SCOPED_READS, execute_scoped_read
from .task_contract import task_specs
from .document_contract import document_specs

# These have no caller-supplied foreign resource target. Category/cohort
# catalogues contain metadata only, not membership: Moodle enforces category
# visibility and cohort view/manage permissions for the connected account.
SELF_READS = frozenset({'site.info','site.functions','user.me','enrol.my-courses',
                       'course.list','course.search','course.categories','cohort.list','course.timeline','calendar.upcoming','grade.overview','message.list','message.conversations','message.unread','content.types'})


def _name_words(text):
    """Lower-case, accent-free words: 'Transformers, LLMs ...' -> ['transformers', 'llms']."""
    import re, unicodedata
    plain = unicodedata.normalize('NFKD', str(text or '')).encode('ascii', 'ignore').decode()
    return re.findall(r'[a-z0-9]+', plain.casefold())


def course_name_matches(query, course):
    """True when every word of the query starts a word of the course's short or full name.

    Teachers name courses by fragments ("Transformers ...", "LLMs RAG", "transf"), with
    other punctuation, accents or word order than the stored name; a plain substring
    test misses those."""
    words = _name_words(query)
    if not words:
        return False
    names = _name_words(course.get('fullname'))+_name_words(course.get('shortname'))
    return all(any(name.startswith(word) for name in names) for word in words)


class MoodleRuntime:
    def __init__(self, store, *, cipher=None, cache_root=None, context=None, owner_email=None):
        self.store=store
        self._cipher=cipher
        self.cache_root=cache_root
        self.context=context if context is not None else {}
        # The helper model that reads documents is resolved from the LAMB user's organization.
        self.owner_email=owner_email

    def snapshot(self):
        snap=self.store.snapshot()
        record=snap['record']
        if not record:
            raise PermissionError('Connect your Moodle account in the Moodle page first')
        snap['policy'].require_connection_url(record['base_url'])
        return snap

    def result_binding(self):
        """Credential-free binding for generic AAC result snapshots."""
        snap = self.snapshot()
        policy = snap['policy']
        return {'generation':snap['generation'], 'base_url':snap['record']['base_url'],
                'moodle_user_id':snap['record']['moodle_user_id'],
                'policy':{'enabled':policy.enabled, 'mode':policy.mode,
                          'write_groups':sorted(policy.write_groups), 'allow_grade_write':policy.allow_grade_write}}

    def validate_result_binding(self, binding, key):
        from .reading import READ_KEYS
        if key.removeprefix('moodle.') in READ_KEYS and (binding.get('document_scope_version') != 1 or not binding.get('course_id')):
            raise PermissionError('Document snapshot lacks verified source-course scope; run a fresh read')
        expected = {k:v for k,v in binding.items() if k not in {'course_id', 'course_ids', 'document_scope_version'}}
        if self.result_binding() != expected or key not in self.available():
            raise PermissionError('Moodle snapshot is no longer accessible; run a fresh read')
        courses = binding.get('course_ids', binding.get('course_id'))
        if courses:
            snap = self.snapshot(); record = snap['record']
            token = (self._cipher or TokenCipher()).decrypt(record['token_encrypted'],
                organization_id=self.store.organization_id, owner_id=self.store.owner_id, base_url=record['base_url'])
            try:
                with MoodleHTTPClient(record['base_url'], token, functions=record.get('functions'), readonly=True) as client:
                    scope = MoodleScope(client, record['moodle_user_id'])
                    for course in courses if isinstance(courses, (tuple, list)) else [courses]:
                        scope.require_teacher(course)
            except Exception as error:
                from .forum_activity import transient_failure
                if transient_failure(error):
                    raise ConnectionError('Moodle is temporarily unavailable. Retry this saved read when it recovers.') from None
                raise
        if self.result_binding() != expected:
            raise PermissionError('Moodle connection changed; snapshot withheld')

    def available(self):
        try:
            snap=self.snapshot()
        except PermissionError:
            return set()
        keys=SELF_READS | SCOPED_READS
        try:
            snap['policy'].require_write('forum')
            keys=keys | FORUM_WRITES
        except PermissionError:
            pass
        try:
            snap['policy'].require_write('grade')
            keys=keys | {'assign.grade'}
        except PermissionError:
            pass
        return {'moodle.'+key for key in keys | task_specs().keys() | document_specs().keys()} | {'moodle.import.file'}

    def task(self, key, params, *, cancel=None, progress=None, full=False):
        from .run_task import run_task
        return run_task(self, key, params, cancel=cancel, progress=progress, full=full)

    def prepare_grade(self, params):
        from .assessment import grade_review
        snap=self.snapshot()
        snap['policy'].require_write('grade')
        record=snap['record']
        if self.context.get('generation') != snap['generation']:
            raise PermissionError('Select the instructor course again after reconnecting')
        token=(self._cipher or TokenCipher()).decrypt(record['token_encrypted'],organization_id=self.store.organization_id,
            owner_id=self.store.owner_id,base_url=record['base_url'])
        with MoodleHTTPClient(record['base_url'],token,functions=record.get('functions'), readonly=True) as client:
            review=grade_review(client,params,owner_moodle_id=record['moodle_user_id'],context=self.context)
        current=self.snapshot()
        if current['generation']!=snap['generation'] or current['policy']!=snap['policy']:
            raise PermissionError('Moodle connection changed during assessment review')
        return dict(review, connection_generation=snap['generation'])

    def prepare_import(self, key, params):
        from .imports import prepare
        snap = self.snapshot(); record = snap['record']
        if self.context.get('generation') != snap['generation']:
            raise PermissionError('List sources again after reconnecting')
        token = (self._cipher or TokenCipher()).decrypt(record['token_encrypted'],
            organization_id=self.store.organization_id, owner_id=self.store.owner_id, base_url=record['base_url'])
        with MoodleHTTPClient(record['base_url'], token, functions=record.get('functions'), readonly=True) as client:
            review = prepare(self, client, record, token, key, params)
        current = self.snapshot()
        if current['generation'] != snap['generation'] or current['policy'] != snap['policy']:
            raise PermissionError('Moodle connection changed during import review')
        return review

    def execute(self, key, params, *, confirmed=False, review=None, cancel=None, progress=None):
        if key in task_specs():
            return self.task(key, params, cancel=cancel, progress=progress)
        snap=self.snapshot()
        record=snap['record']
        cipher=self._cipher or TokenCipher()
        token=cipher.decrypt(record['token_encrypted'],organization_id=self.store.organization_id,
                             owner_id=self.store.owner_id,base_url=record['base_url'])
        if key not in SELF_READS | SCOPED_READS | FORUM_WRITES | {'assign.grade'} | document_specs().keys():
            raise PermissionError('This Moodle command requires a verified course/resource scope')
        if self.context.get('generation') != snap['generation']:
            self.context.clear();self.context['generation']=snap['generation']
        if key in document_specs():
            with MoodleHTTPClient(record['base_url'], token, functions=record.get('functions'), readonly=True) as client:
                from .run_document import run_document
                result = run_document(self, client, snap, record, token, key, params, cancel=cancel, confirmed=confirmed, review=review)
            current = self.snapshot()
            if current['generation'] != snap['generation'] or current['policy'] != snap['policy']:
                raise PermissionError('Moodle connection changed during document operation; result withheld')
            return result
        if key=='assign.grade':
            from .assessment import save_grade
            snap['policy'].require_write('grade')
            if confirmed is not True or not review:
                raise PermissionError('Grade saving requires teacher review and explicit confirmation')
            fresh=self.prepare_grade(params)
            if fresh!=review:
                raise PermissionError('Submission or proposal changed; review the updated proposal before saving')
            with MoodleHTTPClient(record['base_url'],token,functions=record.get('functions'), readonly=False) as client:
                return save_grade(client,params)
        def target_client(raw):
            from .forum_activity import GuardedClient
            from .forum_targets import MAX_REQUESTS,TARGET_SECONDS
            def still_current():
                current=self.snapshot()
                if current['generation'] != snap['generation'] or current['policy'] != snap['policy']:
                    raise PermissionError('Moodle connection changed during forum verification')
            return GuardedClient(raw,revalidate=still_current,cancel=cancel,
                                 max_calls=MAX_REQUESTS,max_seconds=TARGET_SECONDS)

        if key in FORUM_WRITES:
            from .post_forum import post_forum
            return post_forum(self, snap, record, token, key, params, target_client, confirmed=confirmed)

        with MoodleHTTPClient(record['base_url'],token,functions=record.get('functions'), readonly=True) as client:
            if key in SCOPED_READS:
                reader = target_client(client) if key=='forum.posts' else client
                result=execute_scoped_read(reader,key,params,owner_moodle_id=record['moodle_user_id'],context=self.context)
            elif key in {'course.list','course.search'}:
                from .reads import plain
                result=plain(list(MoodleScope(client,record['moodle_user_id']).own_courses().values()))
                if key=='course.search':
                    result=[c for c in result if course_name_matches(params['query'],c)]
                from .course_roles import with_my_roles
                result=with_my_roles(client,result,record['moodle_user_id'])
            else:
                result=execute_read(client,key,params,owner_moodle_id=record['moodle_user_id'])
        # Do not return data into a turn after credentials or policy were revoked
        # while an external read was in flight.
        current=self.snapshot()
        if current['generation']!=snap['generation'] or current['policy']!=snap['policy']:
            raise PermissionError('Moodle connection changed during this command; result withheld')
        return result


def unavailable_reason(store):
    """Why Moodle is unavailable to this account when its organization uses Moodle, in words LEGATUS can repeat
    to the user. None when the organization has not enabled Moodle: there is nothing the user can do then."""
    from .policy import MoodleConfigurationError
    try:
        snap=store.snapshot()
    except (MoodleConfigurationError,PermissionError):
        return None
    policy,record=snap['policy'],snap['record']
    if not policy.enabled:
        return None
    from lamb.services.takeover import active_takeover
    who=('Only the creator can connect Moodle to this account; an administrator acting as them cannot.'
         if active_takeover() else 'The user connects it on the Moodle page in LAMB.')
    if not record:
        return 'This account has no Moodle connection. '+who
    try:
        policy.require_connection_url(record['base_url'])
    except (MoodleConfigurationError,PermissionError,TypeError,KeyError):
        return 'The saved Moodle connection of this account is not valid for this organization. '+who
    return None


def write_limit(policy, group):
    """The organization's reason a Moodle write group is off, or None when it is on."""
    try:
        policy.require_write(group)
    except PermissionError as error:
        if str(error).startswith('This Moodle write group'):
            return f'{group.capitalize()} writes are not enabled by your organization'
        return str(error)
    return None


def attach_to_agent(agent, store):
    """Refresh only appended dynamic facts; leave the pinned prefix intact."""
    from .policy import MoodleConfigurationError
    runtime=MoodleRuntime(store,context=agent.skill_state.setdefault('moodle_context',{}),
                          owner_email=getattr(agent,'approval_owner',None))
    try:
        keys=runtime.available()
        snapshot=runtime.snapshot() if keys else None
    except (MoodleConfigurationError,PermissionError):
        keys,snapshot=set(),None
    agent.skill_state['integrations']=['moodle'] if keys else []
    agent.shell.moodle=runtime
    if hasattr(agent.shell, 'knowledge'): agent.shell.knowledge['moodle']=runtime
    allowed=agent.shell.allowed_commands
    if allowed is not None:
        agent.shell.allowed_commands={key for key in allowed if not key.startswith('moodle.')} | keys
    facts=None
    if snapshot:
        record=snapshot['record']
        facts={'base_url':record['base_url'],'username':record['username'],
               'pack_version':getattr(getattr(agent,'pack',None),'version',None),
               'generation':snapshot['generation'],'commands':sorted(keys),'model':agent.model,'provider':getattr(getattr(agent,'llm_client',None),'_lamb_aac_driver',{}).get('provider','unknown'),'forum_write': 'moodle.forum.post' in keys,'grade_write': 'moodle.assign.grade' in keys}
        if not facts['forum_write']:
            facts['write_limit']=write_limit(snapshot['policy'],'forum')
    else:
        # A fresh session must learn why Moodle is missing, not only a session that lost it.
        reason=unavailable_reason(store)
        if reason:
            facts={'unavailable':reason}
    state=agent.skill_state
    if state.get('moodle_capability')==facts: return
    state['moodle_capability']=facts
    if facts and 'unavailable' in facts:
        text=('Moodle is not available in this session: '+facts['unavailable']+' Moodle commands are unavailable, including any listed earlier. '
              'When the user asks for Moodle courses or data, say this plainly instead of saying you lack a tool.')
    elif facts:
        limit=facts.get('write_limit') or 'writes are off'
        access="forum writes require explicit approval" if facts["forum_write"] else (
            f"forum writes off ({limit})" if facts["grade_write"] else f"read-only ({limit})")
        if facts["grade_write"]: access += "; grade writes require submission/proposal review and explicit approval"
        line=f"Moodle: {facts['base_url']} as {facts['username']}, {access}. AAC driver provider: {facts['provider']}; model: {agent.model}. Student names, posts and grades sent to this driver reach that provider. A hosted provider receives them off premises; a local deployment keeps them on premises."
        line += ' Read-only Moodle commands are automatically authorized: perform the relevant reads for the user request without asking approval. Clarify only genuinely missing or ambiguous scope. Imports are LAMB writes and still require the application approval, even with read-only Moodle access. Never add a preliminary approval menu.'
        references=[spec.reference() for spec in (*task_specs().values(), *document_specs().values())]
        references += ['moodle course list: list your enrolled courses',
                       'Other Moodle commands enabled for this account are listed by lamb help, and lamb moodle GROUP VERB --help gives their arguments. A workflow, when one fits, describes the best procedure; without one you may still use these commands for what the user asks. Never invent a command.']
        references += ['Raw activity/individual commands need moodle course get COURSE_ID first. The news task resolves each course itself. A course ID in a learning scenario is a suggestion, not permission.',
                       'For a resource containing only the requested PDF, use moodle course inventory and moodle import course COURSE_ID --module MODULE_ID --new-library "NAME" to create and import in one approval. For an existing Library use --library ID instead. Resolve names yourself. Never ask teachers for commands or internal IDs.',
                       'moodle import file FILE_ID --library LIBRARY_ID (confirmation required; use file_id from moodle file list, not a local path). Imports go to a Library. Add the documents to a Knowledge Base with kb add.']
        pack=getattr(agent,'pack',None)
        if pack:
            from lamb.aac.skill_loader import list_skills
            workflows=[s for s in list_skills(pack.skills_dir) if s.get('requires_integration')=='moodle']
            if workflows:
                references += ['Workflows for Moodle tasks (load one with lamb skill load ID when it fits):'] + [s['id']+': '+s['description'] for s in workflows]
        text=line+'\nMoodle task commands and workflow entry points:\n'+'\n\n'.join(references)
    else:
        text='Moodle is disconnected or disabled. Previously supplied Moodle commands are unavailable.'
    agent.conversation.append({'role':'user','content':'[System: Moodle capability update]\n'+text})


def integrations_for(auth):
    """Public capability discovery uses connection metadata, never decrypts tokens."""
    from .router import database
    from .store import ConnectionStore
    from .policy import MoodleConfigurationError
    try:
        runtime=MoodleRuntime(ConnectionStore(database(),auth.organization['id'],auth.user['id']))
        return ['moodle'] if runtime.available() else []
    except (PermissionError, RuntimeError, MoodleConfigurationError):
        return []
