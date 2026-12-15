import { describe, expect, it } from 'vitest';
import { defaults, endpoint, parseSummary, select, type Summary, type Filters } from './usage';

const draft: Summary = {
    id: 1, name: 'Lab 1', owner: 'anne@example.org', organization: 'east',
    published: false, created_at: 20, chat_count: 0, message_count: 0, last_activity: null
};
const items: Summary[] = [
    { ...draft, id: 2, name: 'Lab 12', description: 'Rainfall', owner: 'bob@example.org',
        published: true, chat_count: 4, message_count: 20, last_activity: 100 },
    { ...draft, id: 3, name: 'Lab 2', published: true, chat_count: 2, message_count: null, last_activity: 150 },
    draft,
    { ...draft, id: 4, name: 'Lab 3', chat_count: undefined, message_count: undefined },
];
function ids(f: Partial<Filters>) {
    return select(items, { ...defaults(), ...f }, 'ca').map(row => row.id);
}

describe('assistant usage', () => {
    it('sends one unambiguous scope', () => {
        expect(endpoint(null, false)).toEqual('/admin/org-admin/assistants');
        expect(endpoint('a & b', false)).toEqual('/admin/org-admin/assistants?org=a%20%26%20b');
        expect(endpoint('east', true)).toEqual('/admin/org-admin/assistants?all_organizations=true');
    });
    it('keeps new fields optional for a scoped request against an older server', () => {
        const old = [{ id: 2, name: 'A', owner: 'a', published: true, created_at: 1 }];
        expect(parseSummary({ assistants: old }, 'east', false)).toEqual(old);
        expect(() => parseSummary({ assistants: old }, 'east', true)).toThrow();
    });
    it.each([
        null, { assistants: {} }, { assistants: [draft, draft] },
        { assistants: [{ ...draft, organization: 'west' }] },
        { assistants: [{ ...draft, published: 'false' }] },
        { assistants: [{ ...draft, message_count: -1 }] },
        { assistants: [{ ...draft, chat_count: '0' }] },
    ])('rejects invalid or mismatched metadata', body => {
        expect(() => parseSummary(body, 'east', false)).toThrow();
    });
    it('supports combined publication, owner and activity filters', () => {
        expect(ids({ query: '  AnNe@', status: 'published', activity: 'used' })).toEqual([3]);
        expect(ids({ query: 'rain' })).toEqual([2]);
        expect(ids({ status: 'draft', activity: 'unused' })).toEqual([1]);
        expect(ids({ activity: 'unknown' })).toEqual([4, 3]);
    });
    it('sorts numerically, keeps ties stable and leaves unavailable values last', () => {
        expect(ids({ sort: 'name', descending: false })).toEqual([1, 3, 4, 2]);
        expect(ids({ sort: 'last_activity' })).toEqual([3, 2, 4, 1]);
        expect(ids({ sort: 'message_count' })).toEqual([2, 1, 4, 3]);
        expect(ids({ sort: 'message_count', descending: false })).toEqual([1, 2, 4, 3]);
        expect(ids({ sort: 'chat_count' })).toEqual([2, 3, 1, 4]);
        expect(items.map(row => row.id)).toEqual([2, 3, 1, 4]);
    });
});
