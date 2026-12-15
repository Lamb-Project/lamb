import { afterEach, expect, it, vi } from 'vitest';
import { deleteBook, listBooks, openBook, problem, saveBook, shareBook } from './service';

vi.mock('$lib/config', () => ({ getApiUrl: (path: string) => '/creator' + path }));
vi.mock('$lib/session/team', () => ({ activeToken: () => 'workspace' }));

const limits = { max_page_tokens: 2000, max_total_chars: 1000000, max_page_chars: 100000, max_pages: 100 };
const doc = { name: 'Exercises', id: 'b'.repeat(32), revision: 3, owner_name: 'Creator', is_owner: true,
    is_shared: false, page_count: 1, pages: [{title:'Heat',text:'Exercise'}] };
const shelf = { limits, page: 1, per_page: 20, items: [doc], total: 1 };

function response(data: unknown, status = 200) {
    const fetch = vi.fn(async (_url: string, _args: RequestInit) =>
        new Response(status === 204 ? null : JSON.stringify(data), {status}));
    vi.stubGlobal('fetch', fetch);
    return fetch;
}
afterEach(() => vi.unstubAllGlobals());

it('scopes requests to the active workspace and encodes the search', async () => {
    const fetch = response(shelf);
    expect(await listBooks('A & B')).toEqual(shelf);
    const [url, args] = fetch.mock.calls[0];
    expect(url).toBe('/creator/notepads?search=A+%26+B&page=1&per_page=20');
    expect(args.headers).toEqual({Authorization:'Bearer workspace'});
    expect(args.cache).toBe('no-store');
});

it('does not trust an unrelated record, a partial response or a missing revision', async () => {
    response({ ...shelf, limits:null });
    await expect(listBooks()).rejects.toMatchObject({status:502});
    response({ ...doc, pages:[] });
    await expect(openBook(doc.id)).rejects.toMatchObject({status:502});
    response(doc);
    await expect(openBook('c'.repeat(32))).rejects.toMatchObject({status:502});
    await expect(saveBook(doc, doc)).rejects.toMatchObject({status:502});
    await expect(deleteBook(doc)).rejects.toMatchObject({status:502});
});

it('sends only editable content and the revision on save', async () => {
    const fetch = response({...doc,revision:4});
    await saveBook(doc, doc);
    const [,args] = fetch.mock.calls[0];
    expect(JSON.parse(String(args.body))).toEqual({revision:3,pages:doc.pages,name:doc.name});
    expect(args.method).toBe('PUT');
    await saveBook(doc,null);
    expect(fetch.mock.calls[1][1].method).toBe('POST');
    expect(JSON.parse(String(fetch.mock.calls[1][1].body))).toEqual({pages:doc.pages,name:doc.name});
});

it('keeps content out of the sharing request and checks the requested state', async () => {
    const fetch = response({...doc, revision:4, is_shared:true});
    await shareBook(doc);
    expect(JSON.parse(String(fetch.mock.calls[0][1].body))).toEqual({revision:3,is_shared:true});
    response({...doc, revision:4});
    await expect(shareBook(doc)).rejects.toMatchObject({status:502});
});

it('protects delete and every save from other tabs', async () => {
    const fetch = response(null,204);
    await deleteBook(doc);
    expect(fetch.mock.calls[0][0]).toBe('/creator/notepads/'+doc.id+'?revision=3');
    response({},409);
    await expect(saveBook(doc,doc)).rejects.toMatchObject({status:409});
    response({detail:'A Notepad page exceeds the limit of 2000 tokens.'},422);
    await expect(saveBook(doc,doc)).rejects.toMatchObject({overTokens:true});
});

it('keeps numbered positions separate from unique titles and permits an empty book', () => {
    expect(problem({name:'Title',pages:[]})).toBeNull();
    expect(problem({...doc,name:'  '})).toMatchObject({index:-1});
    for (const title of ['123', '١٢', '  ', 'a{b}', ' heat ']) {
        expect(problem({...doc,pages:[...doc.pages,{title,text:'Question'}]})).toMatchObject({index:1});
    }
    expect(problem({...doc,pages:[{title:'Café',text:'A'},{title:'cafe\u0301',text:'B'}]})).toMatchObject({index:1});
    expect(problem({...doc,pages:[{title:'Heat',text:'  \n'}]})).toMatchObject({index:0});
});
