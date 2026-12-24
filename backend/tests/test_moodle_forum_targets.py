"""Reply-target lookup remains in one verified discussion under a fixed request ceiling."""
import json

import pytest

from lamb.moodle.contract import prepare_moodle
from lamb.moodle.forum_activity import GuardedClient
from lamb.moodle.forum_targets import MAX_HINTS, MAX_PAGES, MAX_REQUESTS, remember_evidence
from lamb.moodle.scoped_reads import execute_scoped_read
from lamb.moodle.writes import verify_forum_target
from tests.test_moodle_tasks import Fixture, STAMP


class Course(Fixture):
    def __init__(self):
        super().__init__()
        self.courses=[1]
        self.large=True
        self.change=''
        self.pages=0
        self.contents=0

    def call(self,fn,**kw):
        if not fn.startswith('mod_forum_') and fn!='core_course_get_contents':
            return super().call(fn,**kw)
        self.calls.append((fn,kw))
        if fn=='core_course_get_contents':
            self.contents+=1
            count=100 if self.large else 1
            ids=[] if self.change=='forum_removed' and self.contents==2 else range(20,20+count)
            return [{'id':10,'name':'Units','modules':[{'id':i*2,'instance':i,'modname':'forum'} for i in ids]}]
        if fn=='mod_forum_get_forum_discussions':
            self.pages+=1
            assert kw['perpage']==50 and kw['sortorder'] in (1, 4)
            base=kw['forumid']*10000+kw['page']*50
            rows=[{'id':n+10000000,'discussion':n,'forum':kw['forumid']} for n in range(base,base+50)]
            if self.pages==2 and self.change=='moved':
                rows=[]
            if self.pages==2 and self.change=='new_root':
                rows[3]['id']+=1
            if self.change=='canreply':
                rows[3]['canreply']=False
            return {'discussions':rows}
        assert fn=='mod_forum_get_discussion_posts'
        did=kw['discussionid']
        root={'id':did+10000000,'discussionid':did,'message':'Local thread','timecreated':STAMP}
        nested={'id':did+20000000,'discussionid':did,'parentid':root['id'],'message':'private test text',
                'timecreated':STAMP,'capabilities':{'reply':True}}
        if self.change=='deleted':
            nested['isdeleted']=True
        if self.change=='wrong_discussion':
            nested['discussionid']+=9
        if self.change=='not_allowed':
            nested['capabilities']['reply']=False
        if self.change=='wrong_forum':
            nested['forumid']=12
        if self.change=='wrong_course':
            nested['courseid']=8
        if self.change=='timeout':
            raise TimeoutError('Unavailable')
        return {'posts':[root,nested],'warnings':[{}] if self.change=='warning' else []}


def client(raw):
    return GuardedClient(raw,revalidate=lambda:None,max_calls=MAX_REQUESTS)


def verify(raw,context,post,**options):
    current=client(raw)
    verify_forum_target(current,'forum.reply',dict(post_id=post,**options),owner_moodle_id=70,context=context)
    return current.calls


def opened(raw):
    return [kw['discussionid'] for fn,kw in raw.calls if fn=='mod_forum_get_discussion_posts']


def test_one_exact_thread_in_a_course_with_many_forums_and_pages():
    raw=Course()
    context={'course_id':1}
    did=1190000+95*50+3
    _,params=prepare_moodle(f'moodle forum posts {did} --forum-id 119 --discussion-page 95')
    posts=execute_scoped_read(client(raw),'forum.posts',params,owner_moodle_id=70,context=context)
    assert [row['id'] for row in posts]==[did+10000000,did+20000000]
    assert 'private test text' not in json.dumps(context)
    raw.calls.clear()
    assert verify(raw,context,did+20000000)==7
    assert opened(raw)==[did]
    assert {kw['forumid'] for fn,kw in raw.calls if 'forumid' in kw}=={119}


def test_explicit_reply_coordinates_and_first_post_compatibility():
    raw=Course()
    did=200003
    assert verify(raw,{'course_id':1},did+10000000)==7
    _,params=prepare_moodle('moodle forum reply --post-id 20200003 --forum-id 20 --discussion-id 200003 '
                             '--discussion-page 0 --message Approved')
    verify_forum_target(client(raw),'forum.reply',params,owner_moodle_id=70,context={'course_id':1})
    assert opened(raw)==[did,did]
    with pytest.raises(ValueError):
        prepare_moodle('moodle forum posts 20 --discussion-page 1')
    with pytest.raises(ValueError):
        prepare_moodle('moodle forum posts 20 --forum-id 3 --discussion-page -1')


def test_uncertain_nested_target_has_bounded_metadata_reads_and_never_opens_unrelated_threads():
    raw=Course()
    with pytest.raises(PermissionError,match='forum posts'):
        verify(raw,{'course_id':1},20200003)
    assert raw.pages==MAX_PAGES
    assert not opened(raw) and len(raw.calls)<=MAX_REQUESTS


def test_last_allowed_page_can_be_verified_within_exact_request_budget():
    raw=Course()
    raw.large=False
    did=200003+50*(MAX_PAGES-1)
    assert verify(raw,{'course_id':1},did+20000000,discussion_id=did,forum_id=20)==MAX_REQUESTS
    assert opened(raw)==[did]


@pytest.mark.parametrize('bad',['forum_removed','moved','new_root','deleted','wrong_discussion','wrong_forum',
                                 'wrong_course','not_allowed','warning','canreply','timeout'])
def test_fresh_checks_refuse_changed_or_unavailable_reply_target(bad):
    raw=Course()
    raw.change=bad
    with pytest.raises(TimeoutError if bad=='timeout' else PermissionError):
        verify(raw,{'course_id':1},20200003,discussion_id=200003,forum_id=20)
    assert opened(raw)==[200003] and len(raw.calls)<=MAX_REQUESTS
    assert not any('add_' in fn for fn,_ in raw.calls)


def test_hint_is_only_a_locator_and_role_is_rechecked_before_use():
    raw=Course()
    context={'course_id':1}
    records=[{'course_id':1,'forum_id':20,'discussion_page':0,'discussion_id':200003,'id':20200003,
              'message':'private data'}]
    remember_evidence(context,records)
    raw.student.add(1)
    with pytest.raises(PermissionError):
        verify(raw,context,20200003)
    assert not opened(raw) and not raw.pages
    raw.student.clear()
    assert verify(raw,context,20200003)==7
    with pytest.raises(PermissionError):
        verify(raw,context,20200003,forum_id=21)
    assert opened(raw)==[200003] and 'private data' not in json.dumps(context)


def test_hints_cap_and_coverage_of_only_seen_evidence():
    context={}
    remember_evidence(context,[dict(id=n,discussion_id=n+1,course_id=1,forum_id=20) for n in range(1,501)])
    assert len(context['forum_discussions'])==len(context['forum_posts'])==MAX_HINTS
    assert '1' not in context['forum_posts'] and '500' in context['forum_posts']
