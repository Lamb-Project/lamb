/** Validate the selected account and both schools before showing a transfer as successful. */
export type School = { id: number; slug: string; name: string };
export type Account = { id: number; email: string; organization: { slug: string; name: string };
    organization_role?: string };
export type Choice = { target_organization_slug: string; conflict_strategy: 'rename' | 'fail';
    preserve_admin_role: boolean; migrate_resources: { usage_logs: boolean } };
export type Role = 'member' | 'admin' | 'owner';
export const kinds = ['assistants', 'prompt_templates', 'kb_registry', 'chats', 'usage_logs',
    'collections', 'libraries', 'library_items', 'lti_activities'] as const;
type Count = Record<string, number>;
export type Review = {
    publication_policy: import('./migration').PublicationPolicy;
    user_id: number; email: string; preview_id: string;
    source: School; destination: School; source_role: Role; destination_role: Role;
    last_admin: boolean; can_move: boolean; counts: Count; conflicts: Count; blockers: Count;
};

function counts(value: unknown, required: readonly string[] = []): value is Count {
    return !!value && typeof value === 'object' && !Array.isArray(value)
        && required.every(key => Object.hasOwn(value, key))
        && Object.values(value).every(n => Number.isSafeInteger(n) && n >= 0);
}

function school(value: School, slug: string): boolean {
    return slug.length > 0 && value?.slug === slug
        && Number.isSafeInteger(value.id) && value.id > 0 && typeof value.name === 'string';
}

export function review(value: unknown, account: Account, choice: Choice, target: School): Review {
    const row = value as Review;
    if (row?.user_id !== account.id || row.email !== account.email
        || !school(row.source, account.organization.slug) || !school(row.destination, choice.target_organization_slug)
        || row.destination.id !== target.id || row.destination.id === row.source.id
        || row.source.slug === row.destination.slug || !['admin', 'owner', 'member'].includes(row.source_role)
        || row.destination_role !== (choice.preserve_admin_role ? row.source_role : 'member')
        || typeof row.preview_id !== 'string' || !/^[a-f0-9]{64}$/.test(row.preview_id)
        || typeof row.last_admin !== 'boolean' || typeof row.can_move !== 'boolean'
        || !counts(row.publication_policy, ['destination_limit', 'source_overrides'])
        || !counts(row.counts, kinds) || !counts(row.conflicts, ['assistants', 'prompt_templates'])
        || row.conflicts.assistants > row.counts.assistants
        || row.conflicts.prompt_templates > row.counts.prompt_templates || !counts(row.blockers)
        || row.can_move === Boolean(Object.keys(row.blockers).length)
        || (row.can_move && choice.conflict_strategy === 'fail' && Object.values(row.conflicts).some(Boolean))) {
        throw new Error('Invalid Creator transfer preview');
    }
    return row;
}

export function confirmed(body: unknown, plan: Review): boolean {
    const item = body as Review & { success?: boolean };
    return item?.success === true && item.preview_id === plan.preview_id && item.user_id === plan.user_id
        && item.email === plan.email && item.source?.id === plan.source.id
        && item.destination?.id === plan.destination.id && item.destination?.slug === plan.destination.slug
        && item.destination_role === plan.destination_role;
}

export function observedMove(body: unknown, plan: Review): boolean {
    const profile = body as {user?: {id?: number; email?: string}; organization?: School & {role: string}};
    return profile?.user?.id === plan.user_id && profile.user.email === plan.email
        && profile.organization?.id === plan.destination.id
        && profile.organization.slug === plan.destination.slug && profile.organization.role === plan.destination_role;
}

const groups: Record<string, string> = {
    linked_account: 'linked', lms: 'linked', lti_activities: 'linked',
    shares: 'shared', other_chats: 'shared', shared_sources: 'shared', other_usage: 'shared',
    published: 'published', preferences: 'account', grants: 'account', other_roles: 'account', keys: 'account',
    takeover: 'account', collections: 'resources', libraries: 'resources', library_items: 'resources',
    agent_sessions: 'resources', teams: 'resources', rubrics: 'resources', notepads: 'resources',
    kb_server: 'differentKB', conflicts: 'clash', moodle: 'moodle'
};

export function reasons(blockers: Count): string[] {
    return [...new Set(Object.keys(blockers).map(k => Object.hasOwn(groups, k) ? groups[k] : 'other'))];
}
