import { describe, expect, it } from 'vitest';
import { confirmed, kinds, observedMove, reasons, review, type Choice, type Review } from './creatorMove';

const source = {id: 5, slug: 'first', name: 'First'};
const target = {id: 6, slug: 'second', name: 'Second'};
const account = {id: 12, email: 'teacher@example.invalid', organization: source};
const choice: Choice = {
    target_organization_slug: 'second', conflict_strategy: 'rename', preserve_admin_role: false,
    migrate_resources: {usage_logs: true}
};
const plan: Review = {
    publication_policy: { destination_limit: 0, source_overrides: 0 },
    user_id: 12, email: account.email, preview_id: 'b'.repeat(64), source, destination: target,
    source_role: 'admin', destination_role: 'member', last_admin: true, can_move: true,
    counts: Object.fromEntries(kinds.map(kind => [kind,1])), conflicts: {assistants:0, prompt_templates:0},
    blockers: {}
};

describe('reviewing a Creator move', () => {
    it('binds authorization to a single account and target', () => {
        expect(review(plan,account,choice,target)).toEqual(plan);
        expect(() => review(plan,account,{...choice,preserve_admin_role:true},target)).toThrow();
        expect(() => review(plan,account,choice,{...target,id:33})).toThrow();
    });

    it.each([null, {}, {publication_policy:{destination_limit:-1, source_overrides:0}},
        {publication_policy:undefined}, {counts:{}}, {source:target}, {destination:source}, {last_admin:1},
        {blockers:{teams:1}}, {can_move:false}, {email:'other'}, {user_id:13},
        {preview_id:'changed'}, {conflicts:{assistants:2,prompt_templates:0}},
        {counts:{...plan.counts,assistants:-1}}])('keeps an invalid preview read-only %#', (bad) => {
        const input = bad && Object.keys(bad).length ? {...plan,...bad} : bad;
        expect(() => review(input,account,choice,target)).toThrow();
    });

    it('groups known blockers and safely displays new kinds', () => {
        const blockers = {lms:1, linked_account:1, notepads:1, plugins:2};
        const blocked = review({...plan, can_move:false, blockers},account,choice,target);
        expect(reasons(blocked.blockers)).toEqual(['linked','resources','other']);
    });

    it('accepts only the corresponding receipt and account read', () => {
        const result = {...plan, success:true};
        expect(confirmed(result, plan)).toBe(true);
        for (const bad of [{success:false}, {preview_id:'old'}, {user_id:42}, {destination:source},
                           {destination_role:'admin'}]) {
            expect(confirmed({...result,...bad},plan)).toBe(false);
        }
        const updated = {user:account,organization:{...target,role:'member'}};
        expect(observedMove(updated, plan)).toBe(true);
        expect(observedMove({...updated,user:{...account,id:99}}, plan)).toBe(false);
        expect(observedMove({...updated,organization:{...source,role:'member'}},plan)).toBe(false);
        expect(observedMove({...updated,organization:{...target,role:'owner'}},plan)).toBe(false);
    });
});
