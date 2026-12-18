<script lang="ts">
    import { _, locale } from '$lib/i18n';
    import type { Usage, Counts } from './usageCsv.js';
    import { downloadUsage } from './usageCsv.js';

    let { usage }: {usage:Usage} = $props();
    let downloadFailed = $state(false);
    const formatter = $derived(new Intl.NumberFormat($locale || 'en'));
    const fmt = (n: number) => formatter.format(n);
    const decimal = $derived(formatter.formatToParts(0.5).find(part => part.type === 'decimal')?.value || '.');
    function dollars(n: string | null) {
        if (n == null) return $_('modelAccess.report.unavailable');
        // Keep all digits from the server. Currency formatting would round the smallest charges.
        return $_('modelAccess.report.money', { values: { value: n.replace('.', decimal) } });
    }
    function download() {
        downloadFailed = false;
        try {
            downloadUsage(usage.courses);
        } catch {
            downloadFailed = true;
        }
    }
</script>

{#snippet numbers(row:Counts)}
    <td>{fmt(row.ok)}</td><td>{fmt(row.failed)}</td>
    <td>{fmt(row.input)}</td><td>{fmt(row.output)}</td>
    <td>{fmt(row.used)}</td><td>{dollars(row.estimated_usd)}</td>
{/snippet}

{#snippet labels(name:string)}
    <tr>
        <th scope="col">{name}</th><th scope="col">{$_('modelAccess.report.successful')}</th><th scope="col">{$_('modelAccess.report.failed')}</th>
        <th scope="col">{$_('modelAccess.report.input')}</th><th scope="col">{$_('modelAccess.report.output')}</th>
        <th scope="col">{$_('modelAccess.report.totalTokens')}</th><th scope="col">{$_('modelAccess.report.estimated')}</th>
    </tr>
{/snippet}

<section aria-labelledby="usage-heading">
    <h3 id="usage-heading">{$_('modelAccess.report.title')}</h3>
    <p>{$_('modelAccess.report.range')}</p>
    <p>{$_('modelAccess.report.rates')}</p>
    {#if usage.pending}
        <p role="status">{$_('modelAccess.report.pending', { values: { count: usage.pending } })}</p>
    {/if}
    <button onclick={download} type="button">{$_('modelAccess.report.download')}</button>
    {#if downloadFailed}<p role="alert">{$_('modelAccess.report.downloadError')}</p>{/if}
    <div class="scroll">
        <table aria-label={$_('modelAccess.report.organization')}>
            <thead>{@render labels($_('modelAccess.report.model'))}</thead>
            <tbody>
                {#each usage.models as model}
                    <tr><th scope="row">{model.name || $_('modelAccess.report.unknown')}</th>{@render numbers(model)}</tr>
                {/each}
            </tbody>
            <tfoot><tr><th scope="row">{$_('modelAccess.report.all')}</th>{@render numbers(usage)}</tr></tfoot>
        </table>
    </div>
    <h4>{$_('modelAccess.report.courses')}</h4>
    <p>{$_('modelAccess.report.courseHint')}</p>
    {#each usage.courses as course}
        <details>
            <summary>
                {course.name || $_('modelAccess.report.courseUnavailable')} (#{course.ref})
                {#if !course.grouped} · {$_('modelAccess.report.separate')}{/if}
                · {$_('modelAccess.report.tokens', { values: { count: course.used } })}
                · {dollars(course.estimated_usd)}
            </summary>
            <div class="scroll">
                <table aria-label={$_('modelAccess.report.activityTable', { values: { ref: course.ref } })}>
                    <thead>{@render labels($_('modelAccess.report.activity'))}</thead>
                    <tbody>
                        {#each course.activities as activity}
                            <tr class="activity">
                                <th scope="row">{activity.name} (#{activity.id}){#if activity.status === 'archived'} · {$_('modelAccess.report.archived')}{/if}</th>
                                {@render numbers(activity)}
                            </tr>
                            {#each activity.models as model}
                                <tr><th scope="row" class="model">{model.name || $_('modelAccess.report.unknown')}</th>{@render numbers(model)}</tr>
                            {/each}
                            {#if activity.pending}
                                <tr><td colspan="7">{$_('modelAccess.report.waiting', { values: { count: activity.pending } })}</td></tr>
                            {/if}
                        {/each}
                    </tbody>
                    <tfoot><tr><th scope="row">{$_('modelAccess.report.courseTotal')}</th>{@render numbers(course)}</tr></tfoot>
                </table>
            </div>
        </details>
    {/each}
</section>

<style>
    h3,h4 {font-weight:600; margin:1.2rem 0 .4rem}
    h3 {font-size:1.15rem}
    p {color:#475569; font-size:.9rem; margin:.6rem 0}
    button {background:#173f64; color:white; padding:.6rem 1rem; border-radius:.35rem; min-height:44px; max-width:100%; overflow-wrap:anywhere}
    details {border-block-end:1px solid #cbd5e1}
    summary {cursor:pointer; padding:.8rem 0; overflow-wrap:anywhere}
    .scroll {overflow-x:auto}
    table {font-size:.92rem; width:100%; margin-top:.8rem; border-collapse:collapse}
    th,td {padding:.6rem; text-align:right; font-variant-numeric:tabular-nums; border-bottom:1px solid #cbd5e1}
    th:first-child {text-align:left; overflow-wrap:anywhere; min-width:8rem}
    .activity, tfoot {background:#f1f5f9; font-weight:600}
    .model {padding-inline-start:1.5rem; font-weight:400}
</style>
