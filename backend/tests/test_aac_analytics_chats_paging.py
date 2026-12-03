"""analytics.chats states its page position (JAP PAG-02, 2 December 2026).

The command used to return a bare list, so LEGATUS could only infer the end
of a chat listing from an empty page, and reported a page it never fetched.
These tests pin that the result carries the server's paging fields, that a
bounded model preview keeps them without showing fewer rows than the old
bare list did, and that the audit summary shows them.
No network or database required.
"""
import unittest
from types import SimpleNamespace as N
from unittest.mock import AsyncMock

from lamb.aac.agent.summarize import summarize_result
from lamb.aac.liteshell.commands import unread_listing_pages
from lamb.aac.liteshell.shell import LiteShell
from lamb.aac.result_store import compact, preview
from tests.test_aac_legacy import agent, message, tool, turn


def chats(first, count):
    return [{'id': f'chat-{i:03d}', 'title': f'Chat {i:03d}', 'user_id': 'User_001', 'user_name': 'User_001',
             'user_email': None, 'message_count': 1, 'created_at': '2026-11-06T21:20:09',
             'updated_at': '2026-11-06T21:20:09', 'source': 'owi'} for i in range(first, first + count)]


def server_page(page, per_page, total):
    """The creator analytics endpoint's ChatListResponse for a listing of `total` chats."""
    start = (page - 1) * per_page
    return {'chats': chats(start, max(0, min(per_page, total - start))), 'total': total, 'page': page,
            'per_page': per_page, 'total_pages': (total + per_page - 1) // per_page}


class AnalyticsChatsPagingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.http = N(get=AsyncMock())
        self.shell = LiteShell('http://unused', 'private-token', 'test@example.test', 1, _http_client=self.http)

    async def run_page(self, page, per_page, total):
        self.http.get.return_value = server_page(page, per_page, total)
        result = await self.shell.execute(f'lamb analytics chats 91 --page {page} --per-page {per_page}')
        self.assertTrue(result.success, result.error)
        return result.data

    async def test_middle_page_says_more_pages_exist(self):
        data = await self.run_page(2, 10, 30)
        self.assertEqual({k: v for k, v in data.items() if k != 'chats'},
                         {'page': 2, 'per_page': 10, 'total': 30, 'total_pages': 3, 'has_more': True,
                          'sources': {'owi': 10}})
        self.assertEqual([c['id'] for c in data['chats']], [f'chat-{i:03d}' for i in range(10, 20)])

    async def test_last_page_says_no_more_pages(self):
        data = await self.run_page(3, 10, 30)
        self.assertEqual((data['page'], data['total_pages'], data['has_more'], len(data['chats'])), (3, 3, False, 10))
        data = await self.run_page(1, 50, 30)
        self.assertEqual((data['page'], data['total_pages'], data['has_more'], len(data['chats'])), (1, 1, False, 30))

    async def test_page_past_the_end_is_empty_and_says_so(self):
        for page in (1, 2, 3):
            await self.run_page(page, 10, 30)
        data = await self.run_page(4, 10, 30)
        self.assertEqual(data, {'page': 4, 'per_page': 10, 'total': 30, 'total_pages': 3, 'has_more': False,
                                'sources': {}, 'chats': []})

    async def test_empty_listing_has_no_pages(self):
        data = await self.run_page(1, 20, 0)
        self.assertEqual(data, {'page': 1, 'per_page': 20, 'total': 0, 'total_pages': 0, 'has_more': False,
                                'sources': {}, 'chats': []})

    async def test_missing_paging_fields_are_unknown_not_invented(self):
        self.http.get.return_value = {'chats': chats(0, 2)}
        result = await self.shell.execute('lamb analytics chats 91 --page 2 --per-page 5')
        self.assertEqual({k: v for k, v in result.data.items() if k != 'chats'},
                         {'page': 2, 'per_page': 5, 'total': None, 'total_pages': None, 'has_more': None,
                          'sources': {'owi': 2}})

    async def test_bounded_model_preview_keeps_paging_fields(self):
        # A page of 100 exceeds the model result limit, so the list is compacted; the position must survive it.
        data = await self.run_page(1, 100, 151)
        projected = compact({'success': True, 'data': data}, store=None, origin={'command': 'analytics.chats'})
        self.assertTrue(projected['context_result']['truncated'])
        self.assertEqual({k: projected['data'][k] for k in ('page', 'per_page', 'total', 'total_pages', 'has_more')},
                         {'page': 1, 'per_page': 100, 'total': 151, 'total_pages': 2, 'has_more': True})
        # The paging fields must not shrink the rows shown: as many as the old bare list showed.
        bare = compact({'success': True, 'data': data['chats']}, store=None, origin={'command': 'analytics.chats'})
        rows = projected['data']['chats']
        self.assertEqual((rows['total'], rows['shown'], rows['items']),
                         (100, bare['data']['shown'], bare['data']['items']))
        self.assertEqual(rows['shown'], 100)

    async def test_paged_rows_keep_the_top_level_list_budget(self):
        # Long rows that only fit compacted: 30 fill the top-level budget, not the nested one.
        rows = [dict(c, id=f'pagination-20261202a-93-internal-{i:03d}', title=f'PaginationQA internal {i:03d}' + ' x' * 20)
                for i, c in enumerate(chats(0, 30))]
        data = {'page': 1, 'per_page': 30, 'total': 151, 'total_pages': 6, 'has_more': True, 'chats': rows}
        projected = compact({'success': True, 'data': data}, store=None, origin={'command': 'analytics.chats'})
        bare = compact({'success': True, 'data': rows}, store=None, origin={'command': 'analytics.chats'})
        self.assertTrue(projected['context_result']['truncated'])
        self.assertEqual(projected['data']['chats']['shown'], bare['data']['shown'])
        self.assertEqual(projected['data']['chats']['shown'], 30)

    async def test_the_page_counts_its_chats_by_source(self):
        # JAP PAG-03, 2 December: the model tallied 22 OWI and 13 internal for 23 and 12.
        mixed = chats(0, 3) + [dict(c, source='lamb_internal') for c in chats(3, 2)]
        self.http.get.return_value = {'chats': mixed, 'page': 1, 'per_page': 20, 'total': 5, 'total_pages': 1}
        data = (await self.shell.execute('lamb analytics chats 91')).data
        self.assertEqual(data['sources'], {'owi': 3, 'lamb_internal': 2})
        projected = compact({'success': True, 'data': dict(data, chats=chats(0, 100))}, store=None, origin={'command': 'analytics.chats'})
        self.assertEqual(projected['data']['sources'], {'owi': 3, 'lamb_internal': 2})
        self.assertEqual(projected['data']['chats']['shown'], preview(chats(0, 100))['shown'], 'counts keep the top-level budget')

    def test_text_beside_the_list_keeps_the_nested_budget(self):
        # Only numbers, booleans and nulls beside the rows are small enough for the top-level budget to stay bounded.
        rows = chats(0, 100)
        paged = preview({'total': 100, 'has_more': False, 'chats': rows})['chats']
        texted = preview({'total': 100, 'note': 'n' * 200, 'chats': rows})['chats']
        self.assertEqual(paged['shown'], 100)
        self.assertEqual(texted['shown'], preview(rows, depth=1)['shown'])
        self.assertLess(texted['shown'], 100)

    async def test_audit_summary_shows_page_position(self):
        self.http.get.return_value = server_page(2, 10, 30)
        result = await self.shell.execute('lamb analytics chats 91 --page 2 --per-page 10')
        self.assertEqual(summarize_result('analytics.chats', result), 'page 2/3, 10 of 30 chats')
        self.http.get.return_value = server_page(4, 10, 30)
        result = await self.shell.execute('lamb analytics chats 91 --page 4 --per-page 10')
        self.assertEqual(summarize_result('analytics.chats', result), 'page 4/3, 0 of 30 chats')
        self.http.get.return_value = {'chats': []}
        result = await self.shell.execute('lamb analytics chats 91')
        self.assertEqual(summarize_result('analytics.chats', result), 'page 1/?, 0 of ? chats')


if __name__ == '__main__':
    unittest.main()


class UnreadPagesTests(unittest.IsolatedAsyncioTestCase):
    """JAP PAG-04, round 4 (3 December 2026): after pages 1, 8 and 9 of a 151-chat listing,
    LEGATUS told the teacher the listing was complete."""
    def setUp(self):
        self.http = N(get=AsyncMock())
        self.shell = LiteShell('http://unused', 'private-token', 'test@example.test', 1, _http_client=self.http)

    async def page(self, page, total=151, extra=''):
        self.http.get.return_value = server_page(page, 20, total)
        result = await self.shell.execute(f'lamb analytics chats 91 --page {page} --per-page 20{extra}')
        self.assertTrue(result.success, result.error)
        return result.data

    async def test_the_last_page_names_the_pages_not_read(self):
        self.assertNotIn('unread_pages', await self.page(1))
        for last in (8, 9):  # the last page, then the empty page past it
            data = await self.page(last)
            self.assertEqual(data['unread_pages'], '2-7')
            self.assertIn('6 of 8 pages of this listing were not read in this turn: 2-7', data['listing_note'])

    async def test_a_listing_read_in_full_carries_no_note(self):
        for n in range(1, 9):
            data = await self.page(n)
        self.assertNotIn('unread_pages', data)
        self.assertNotIn('listing_note', data)

    async def test_another_filter_is_another_listing(self):
        for n in range(1, 8):
            await self.page(n)
        data = await self.page(8, extra=' --search bees')
        self.assertEqual(data['unread_pages'], '1-7')

    async def test_the_note_reaches_the_model_preview_with_every_row(self):
        await self.page(1, total=400)
        data = await self.page(20, total=400)
        shown = preview(data)
        self.assertEqual((shown['unread_pages'], len(shown['chats'])), ('2-19', 20))
        self.assertIn('not complete', shown['listing_note'])


class UnreadPagesTurnEndTests(unittest.IsolatedAsyncioTestCase):
    """JAP PAG-04, round 5 (3 December 2026): with unread_pages '2-7' in the results, two of three
    runs still answered after pages 1, 8 and 9. The turn's end asks once to read them or say so."""
    def setUp(self):
        self.http = N(get=AsyncMock())
        self.shell = LiteShell('http://unused', 'private-token', 'test@example.test', 1, _http_client=self.http)

    async def page(self, page, extra=''):
        self.http.get.return_value = server_page(page, 20, 151)
        result = await self.shell.execute(f'lamb analytics chats 208 --page {page} --per-page 20{extra}')
        self.assertTrue(result.success, result.error)

    async def test_the_gap_is_named_with_the_command_to_continue(self):
        for n in (1, 8, 9):
            await self.page(n)
        self.assertEqual(unread_listing_pages(self.shell.knowledge), [('lamb analytics chats 208 --per-page 20', '2-7')])
        for n in range(2, 8):
            await self.page(n)
        self.assertEqual(unread_listing_pages(self.shell.knowledge), [])

    async def test_no_gap_before_the_end_is_read_and_filters_are_named(self):
        await self.page(1)
        self.assertEqual(unread_listing_pages(self.shell.knowledge), [])  # page 1 alone answers a total
        await self.page(8, extra=" --search 'two words'")
        self.assertEqual(unread_listing_pages(self.shell.knowledge),
                         [("lamb analytics chats 208 --per-page 20 --search 'two words'", '1-7')])

    async def test_the_turn_reads_the_pages_after_one_followup(self):
        for streaming in (False, True):
            with self.subTest(streaming=streaming):
                a, provider, shell = agent([message('Total 151; I read pages 1 and 8.'),
                                            message('', [tool('lamb analytics chats 208 --per-page 20 --page 2')]),
                                            message('All 151 read.')])
                shell.knowledge = {'analytics_chats_pages': {('208', (('per_page', '20'),)): {1, 8, 9}},
                                   'analytics_chats_ends': {('208', (('per_page', '20'),)): 8}}
                a.required_skill = lambda *args: None
                answer = await turn(a, streaming, 'list every conversation')
                self.assertEqual(answer, 'All 151 read.')  # the reply past the gap is not shown
                self.assertFalse(any('I read pages 1 and 8' in (m.get('content') or '') for m in a.conversation))
                note = provider.calls[1]['messages'][-1]
                self.assertEqual(note['role'], 'system')
                self.assertIn('`lamb analytics chats 208 --per-page 20`, pages 2-7', note['content'])
                self.assertEqual(len(provider.calls), 3)  # one follow-up only, though the gap stays in this fake

    async def test_a_turn_without_listings_ends_as_before(self):
        a, provider, shell = agent([message('Done.')])
        a.required_skill = lambda *args: None
        self.assertEqual(await turn(a, False, 'hello'), 'Done.')
        self.assertEqual(len(provider.calls), 1)
