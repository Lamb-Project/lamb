"""Independent traversal expectations for bounded Moodle news and stored evidence."""
import json
import threading
from unittest.mock import patch

import pytest

from lamb.moodle.forum_activity import TaskCancelled
from lamb.moodle.forum_traversal import CURSOR_VERSION
from lamb.moodle.runs import RunStore
from tests.test_moodle_tasks import PARAMS,STAMP,Fixture,store
from tests.test_moodle_resume import LargeFixture,execute,finish


class TwoForums(Fixture):
    def __init__(self,bad_page=None,bad_discussion=None):
        super().__init__()
        self.courses=[1]
        self.bad_page=bad_page
        self.bad_discussion=bad_discussion

    def call(self,fn,**kw):
        if fn=='mod_forum_get_forums_by_courses':
            self.calls.append((fn,kw))
            return [{'id':10,'course':1,'name':'first'},{'id':11,'course':1,'name':'last'}]
        if fn=='mod_forum_get_forum_discussions' and kw['forumid']==10 and self.bad_page is not None:
            self.calls.append((fn,kw))
            return self.bad_page
        if fn=='mod_forum_get_discussion_posts' and kw['discussionid']==100 and self.bad_discussion is not None:
            self.calls.append((fn,kw))
            return self.bad_discussion
        return super().call(fn,**kw)


def test_empty_warned_page_is_terminal_for_one_forum_only(tmp_path):
    raw=TwoForums(bad_page={'discussions':[],'warnings':[{'message':'PRIVATE'}]})
    result=execute(tmp_path,raw)
    saved=store(tmp_path).read(result['result_id'])
    assert not result['continue_command'] and result['coverage']['traversal_finished']
    assert not result['coverage']['complete'] and 'PRIVATE' not in json.dumps(saved)
    assert [row['reason'] for row in saved['courses'][0]['forums'] if row.get('reason')]==['moodle_warnings']
    assert [p['id'] for p in saved['posts']]==[1100]
    assert [kw['page'] for fn,kw in raw.calls if kw.get('forumid')==10]==[0]
    assert len(raw.calls)<=10


@pytest.mark.parametrize('bad_page', [
    {'discussions':None}, {'discussions':[False]}, {'discussions':[{'id':1,'discussion':0}]},
    {'discussions':[{'id':True}]},{'discussions':[{'id':55,'forum':222}]},
    {'discussions':[{'id':12},{'id':12}]},{'discussions':[],'warnings':'bad'},
    {'discussions':[{'id':n+1} for n in range(51)]},[],
])
def test_bad_pages_never_block_a_later_forum(tmp_path,bad_page):
    raw=TwoForums(bad_page=bad_page)
    result=execute(tmp_path,raw)
    assert result['coverage']['traversal_finished'] and not result['coverage']['complete']
    assert [p['id'] for p in store(tmp_path).read(result['result_id'])['posts']]==[1100]
    assert len(raw.calls)<=10


@pytest.mark.parametrize('bad_discussion', [
    {'posts':[]}, {'posts':[{'id':13,'timecreated':STAMP,'discussionid':101}]},
    {'posts':[{'id':13,'timecreated':STAMP,'discussionid':100,'forumid':11}]},
    {'posts':[{'id':13,'timecreated':STAMP,'discussionid':100,'isdeleted':True,'message':'gone'}]},
    {'posts':[{}]},{'posts':'broken'}, {'posts':[{'id':13,'timecreated':True,'discussionid':100}]},
])
def test_empty_moved_or_deleted_threads_remain_partial(tmp_path,bad_discussion):
    raw=TwoForums(bad_discussion=bad_discussion)
    result=execute(tmp_path,raw)
    assert not result['continue_command'] and not result['coverage']['complete']
    saved=store(tmp_path).read(result['result_id'])
    assert [p['id'] for p in saved['posts']]==[1100] and 'gone' not in json.dumps(saved)


def test_identical_posts_on_moodle_page_are_never_counted_twice(tmp_path):
    post={'id':73,'timecreated':STAMP,'discussionid':100}
    raw=TwoForums(bad_discussion={'posts':[post,post]})
    result=execute(tmp_path,raw)
    assert not result['coverage']['complete']
    assert [p['id'] for p in store(tmp_path).read(result['result_id'])['posts']]==[73,1100]


@pytest.mark.parametrize('field,value',[('id',5522),('pinned',1)])
def test_resume_verifies_root_post_and_pinning_even_for_same_discussion(tmp_path,field,value):
    raw=LargeFixture((8,))
    first=execute(tmp_path,raw,max_calls=5)
    assert first['coverage']['posts_found']==1
    original=raw.call
    def changed(fn,**kw):
        result=original(fn,**kw)
        if fn=='mod_forum_get_forum_discussions' and kw['page']==0:
            result['discussions'][0][field]=value
        return result
    raw.call=changed
    result=execute(tmp_path,raw,first['result_id'])
    assert not result['continue_command'] and not result['coverage']['complete']
    assert 'discussion_paging_changed' in json.dumps(store(tmp_path).read(result['result_id']))
    assert result['coverage']['posts_found']==1


@pytest.mark.parametrize('version',[None,1,999])
def test_unknown_or_old_cursor_preserves_the_prior_result_and_requires_new_run(tmp_path,version):
    raw=LargeFixture((12,))
    first=execute(tmp_path,raw,max_calls=8)
    runs=RunStore(store(tmp_path))
    saved=store(tmp_path).read(first['result_id'])
    before=len(raw.calls)
    with runs.lock():
        run=runs.read(first['run']['id'])
        assert run['state'].pop('cursor_version')==CURSOR_VERSION
        if version:
            run['state']['cursor_version']=version
        runs.save(run)
    listed=runs.listing()['runs'][0]
    assert listed['restart_required'] and not listed['continue_command'] and not listed['finished']
    with pytest.raises(ValueError,match='Start a new news check'):
        execute(tmp_path,raw,first['result_id'])
    assert len(raw.calls)==before and store(tmp_path).read(first['result_id'])==saved


def test_revoking_one_course_withholds_combined_result_replay_and_resume(tmp_path):
    raw=LargeFixture((1,60))
    first=execute(tmp_path,raw,max_calls=15)
    second=execute(tmp_path,raw,first['result_id'],max_calls=15)
    assert {p['course_id'] for p in store(tmp_path).read(first['result_id'])['posts']}=={1,2}
    raw.student.add(2)
    before=len(raw.calls)
    for result in (first,second):
        with pytest.raises(PermissionError,match='whole result is withheld'):
            execute(tmp_path,raw,result['result_id'])
    assert not any(fn.startswith('mod_forum_') for fn,_ in raw.calls[before:])
    new=execute(tmp_path,raw)
    assert not new['coverage']['complete'] and new['coverage']['courses']=={'ok':1,'excluded':1}
    assert [p['id'] for p in store(tmp_path).read(new['result_id'])['posts']]==[100000]


def test_budget_during_authorization_withholds_prior_data_and_preserves_handle(tmp_path):
    raw=LargeFixture((1,40))
    first=execute(tmp_path,raw,max_calls=15)
    runs=RunStore(store(tmp_path))
    with pytest.raises(PermissionError,match='Result withheld'):
        execute(tmp_path,raw,first['result_id'],max_calls=2)
    assert runs.listing()['runs'][0]['result_id']==first['result_id']
    restored=execute(tmp_path,raw,first['result_id'])
    assert restored['coverage']['complete']
    assert {p['id'] for p in store(tmp_path).read(restored['result_id'])['posts']}==raw.expected


def test_stop_during_checkpoint_makes_no_more_remote_requests_and_can_restart(tmp_path,monkeypatch):
    raw=LargeFixture((25,))
    cancelled=threading.Event()
    persist=RunStore.save
    def stop(self,run):
        persist(self,run)
        if len(run['state']['snapshot']['posts'])==5:
            cancelled.set()
    monkeypatch.setattr(RunStore,'save',stop)
    with pytest.raises(TaskCancelled):
        execute(tmp_path,raw,cancel=cancelled)
    assert sum(fn=='mod_forum_get_discussion_posts' for fn,_ in raw.calls)==5
    saved=RunStore(store(tmp_path)).listing()['runs'][0]
    final=execute(tmp_path,raw,saved['result_id'])
    assert final['coverage']['complete'] and final['coverage']['posts_found']==25
    assert sum(fn=='mod_forum_get_discussion_posts' for fn,_ in raw.calls)==25


@pytest.mark.parametrize('count,maximum',[(1,8),(20,145),(100,1120)])
def test_small_forums_scale_within_the_measured_fixture_budget(tmp_path,count,maximum):
    raw=LargeFixture((1,)*count)
    counts=[]
    saved=RunStore.save
    def save(self,run):
        counts.append(len(run['state']['snapshot']['posts']))
        saved(self,run)
    with patch.object(RunStore,'save',save):
        replies=finish(tmp_path,raw,execute(tmp_path,raw))
    final=replies[-1]
    assert final['coverage']['complete']
    assert {p['id'] for p in store(tmp_path).read(final['result_id'])['posts']}==raw.expected
    assert all(r['budget']['requests_used']<=160 for r in replies)
    assert len(raw.calls)==final['budget']['total_requests_used']<=maximum
    assert len(counts)<=len(raw.calls)+5*len(replies)
    assert sum(fn=='mod_forum_get_discussion_posts' for fn,_ in raw.calls)==count
    assert sum(fn=='mod_forum_get_forum_discussions' for fn,_ in raw.calls)<=count*3+len(replies)-1


def test_empty_forums_finish_with_one_listing(tmp_path):
    raw=LargeFixture((0,))
    final=execute(tmp_path,raw)
    assert final['coverage']['complete'] and final['coverage']['posts_found']==0
    assert sum(fn=='mod_forum_get_forum_discussions' for fn,_ in raw.calls)==1
