/** Validate the preview and receipt before enabling a write or claiming success. */
export type School = { slug: string; name: string; is_system?: boolean };
export type Strategy = 'rename' | 'fail' | 'skip';
export const kinds = ['users', 'assistants', 'templates', 'kbs', 'usage_logs'] as const;
type Counts = Record<string, number>;
type Clash = { id: number; name: string };
export type PublicationPolicy = { destination_limit: number; source_overrides: number };
export type Preview = {
    publication_policy: PublicationPolicy;
    from: string;
    to: string;
    can_migrate: boolean;
    resources: Counts;
    conflicts: { assistants: Clash[]; templates: Clash[] };
    retained_resources: Counts;
    blocking_resources: Counts;
};
export type Receipt = {
    success: true;
    source_deleted: boolean;
    resources_migrated: Counts;
    conflicts_resolved: Counts;
    retained_resources: Counts;
    warnings: string[];
};

function counts(value: unknown, required: readonly string[] = []): value is Counts {
    return !!value && typeof value === 'object' && !Array.isArray(value)
        && required.every(key => Object.hasOwn(value, key))
        && Object.values(value).every(n => Number.isSafeInteger(n) && n >= 0);
}

function clashes(value: unknown): value is Clash[] {
    return Array.isArray(value) && value.every(item => Number.isSafeInteger(item?.id)
        && item.id > 0 && typeof item.name === 'string');
}

export function preview(body: unknown, from: string, to: string): Preview {
    const data = body as Preview & { source_org_slug?: string };
    if (!from || !to || from === to || data?.source_org_slug !== from
        || typeof data.can_migrate !== 'boolean'
        || !counts(data.publication_policy, ['destination_limit', 'source_overrides'])
        || !counts(data.resources, kinds) || !counts(data.retained_resources) || !counts(data.blocking_resources)
        || data.can_migrate === Boolean(Object.keys(data.blocking_resources).length)
        || !clashes(data.conflicts?.assistants) || !clashes(data.conflicts?.templates)
        || data.conflicts.assistants.length > data.resources.assistants
        || data.conflicts.templates.length > data.resources.templates) {
        throw new Error('Invalid migration preview');
    }
    return { ...data, from, to };
}

export function receipt(body: unknown, deleting: boolean): Receipt {
    const data = body as Receipt;
    if (data?.success !== true || data.source_deleted !== deleting
        || !counts(data.resources_migrated, [...kinds, 'roles']) || !counts(data.retained_resources)
        || !counts(data.conflicts_resolved, ['assistants_renamed', 'templates_renamed',
            'assistants_skipped', 'templates_skipped'])
        || !Array.isArray(data.warnings) || !data.warnings.every(s => typeof s === 'string')
        || (deleting && (Object.keys(data.retained_resources).length > 0
            || data.conflicts_resolved.assistants_skipped || data.conflicts_resolved.templates_skipped))) {
        throw new Error('Unconfirmed migration result');
    }
    return data;
}

export function mayRemove(plan: Preview, strategy: Strategy) {
    return plan.can_migrate && !Object.keys(plan.retained_resources).length
        && (strategy === 'rename' || (!plan.conflicts.templates.length && !plan.conflicts.assistants.length));
}

export function mayMove(plan: Preview | null, from: string, to: string, strategy: Strategy, deleting: boolean) {
    return !!plan?.can_migrate && plan.from === from && plan.to === to
        && ['fail', 'skip', 'rename'].includes(strategy)
        && (strategy !== 'fail' || (!plan.conflicts.templates.length && !plan.conflicts.assistants.length))
        && (!deleting || mayRemove(plan, strategy));
}
