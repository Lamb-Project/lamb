import { describe, expect, it } from 'vitest';
import { mayMove, mayRemove, preview, receipt } from './migration';

const resources = { users: 2, assistants: 3, templates: 1, kbs: 2, usage_logs: 5 };
const sample = { can_migrate: true, source_org_slug: 'a', resources,
    publication_policy: { destination_limit: 1, source_overrides: 0 },
    retained_resources: {}, blocking_resources: {},
    conflicts: { assistants: [{ id: 21, name: 'Seminar' }], templates: [] } };
const signed = { success: true, source_deleted: true, resources_migrated: { ...resources, roles: 2 },
    conflicts_resolved: { assistants_renamed: 1, templates_renamed: 0, assistants_skipped: 0, templates_skipped: 0 },
    retained_resources: {}, warnings: ['Renamed'] };

describe('organization migration previews', () => {
    it('can only apply to the selected pair of schools', () => {
        const plan = preview(sample, 'a', 'b');
        expect(mayMove(plan, 'a', 'b', 'rename', true)).toBe(true);
        expect(mayMove(plan, 'a', 'c', 'rename', false)).toBe(false);
        expect(mayMove(plan, 'b', 'a', 'rename', false)).toBe(false);
        expect(mayMove(null, 'a', 'b', 'rename', true)).toBe(false);
        expect(() => preview(sample, 'a', 'a')).toThrow();
        expect(() => preview(sample, 'stale', 'b')).toThrow();
    });

    it('never pairs a skipped resource with source removal', () => {
        const plan = preview(sample, 'a', 'b');
        expect(mayMove(plan, 'a', 'b', 'skip', false)).toBe(true);
        expect(mayMove(plan, 'a', 'b', 'skip', true)).toBe(false);
        expect(mayMove(plan, 'a', 'b', 'fail', false)).toBe(false);
        expect(mayRemove(plan, 'skip')).toBe(false);
        const clean = preview({ ...sample, conflicts: { assistants: [], templates: [] } }, 'a', 'b');
        expect(mayMove(clean, 'a', 'b', 'fail', true)).toBe(true);
        expect(mayRemove(clean, 'skip')).toBe(true);
    });

    it('distinguishes retained history from a broken ownership link', () => {
        const history = preview({ ...sample, retained_resources: { call_log: 1 } }, 'a', 'b');
        expect(mayMove(history, 'a', 'b', 'rename', false)).toBe(true);
        expect(mayMove(history, 'a', 'b', 'rename', true)).toBe(false);
        const blocked = preview({ ...sample, can_migrate: false, blocking_resources: { rubrics: 1 } }, 'a', 'b');
        expect(mayMove(blocked, 'a', 'b', 'rename', false)).toBe(false);
    });

    it.each([
        { publication_policy: undefined }, { publication_policy: { destination_limit: 1, source_overrides: -1 } },
        { blocking_resources: undefined }, { retained_resources: undefined }, { can_migrate: 1 },
        { blocking_resources: { creator_teams: 2 } }, { retained_resources: { call_log: -1 } },
        { resources: { ...resources, kbs: '0' } }, { conflicts: { assistants: false } },
        { resources: { ...resources, assistants: 0 } }
    ])('requires complete, consistent counts for %j', patch => {
        expect(() => preview({ ...sample, ...patch }, 'a', 'b')).toThrow();
    });
});

describe('organization transfer receipt', () => {
    it('verifies both variants of the source disposition', () => {
        expect(receipt(signed, true)).toEqual(signed);
        const kept = { ...signed, source_deleted: false, retained_resources: { call_log: 20 } };
        expect(receipt(kept, false)).toEqual(kept);
        expect(() => receipt(kept, true)).toThrow();
        expect(() => receipt(signed, false)).toThrow();
    });

    it.each([
        { success: false }, { source_deleted: 1 }, { retained_resources: { lti_activities: 2 } },
        { resources_migrated: { users: 0 } }, { warnings: [null] },
        { conflicts_resolved: { ...signed.conflicts_resolved, templates_skipped: 1 } }
    ])('cannot confirm a transfer from an ambiguous receipt %j', patch => {
        expect(() => receipt({ ...signed, ...patch }, true)).toThrow();
    });
});
