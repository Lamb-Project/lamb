<script lang="ts">
    import type { Usage, Counts } from './usageCsv.js';
    import { downloadUsage } from './usageCsv.js';

    let { usage }: {usage:Usage} = $props();
    let downloadFailed = $state(false);
    const fmt = (n:number) => Number(n).toLocaleString('en-US');
    const dollars = (n:string|null) => n == null ? 'Unavailable' : '$' + n;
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
        <th scope="col">{name}</th><th scope="col">Successful</th><th scope="col">Failed</th>
        <th scope="col">Input</th><th scope="col">Output</th>
        <th scope="col">Total tokens</th><th scope="col">Estimated USD</th>
    </tr>
{/snippet}

<section aria-labelledby="usage-heading">
    <h3 id="usage-heading">LLM access usage</h3>
    <p>All recorded activities, including archived ones. The allowance table below covers active activities.</p>
    <p>Cost estimates use the current input and output rates for this organization's model names. They omit discounts and other provider charges. An estimate is unavailable if any tokens lack a rate or a model.</p>
    {#if usage.pending}
        <p role="status">{fmt(usage.pending)} tokens from retired keys are included in totals and still await a detailed log. They have no model or cost estimate yet.</p>
    {/if}
    <button onclick={download} type="button">Download usage by course, activity and model (CSV)</button>
    {#if downloadFailed}<p role="alert">Could not create the usage file. Try the download again.</p>{/if}
    <div class="scroll">
        <table aria-label="All models in this organization">
            <thead>{@render labels('Model')}</thead>
            <tbody>
                {#each usage.models as model}
                    <tr><th scope="row">{model.name || 'Unknown model'}</th>{@render numbers(model)}</tr>
                {/each}
            </tbody>
            <tfoot><tr><th scope="row">All activities</th>{@render numbers(usage)}</tr></tfoot>
        </table>
    </div>
    <h4>Courses</h4>
    <p>Each course reference is its first activity number. An activity without verified course information appears separately.</p>
    {#each usage.courses as course}
        <details>
            <summary>{course.name || 'Course unavailable'} (#{course.ref}){course.grouped ? '' : ' · separate activity'} · {fmt(course.used)} tokens · {dollars(course.estimated_usd)}</summary>
            <div class="scroll">
                <table aria-label={'Activities in course #' + course.ref}>
                    <thead>{@render labels('Activity and model')}</thead>
                    <tbody>
                        {#each course.activities as activity}
                            <tr class="activity">
                                <th scope="row">{activity.name} (#{activity.id}){activity.status === 'archived' ? ' · archived' : ''}</th>
                                {@render numbers(activity)}
                            </tr>
                            {#each activity.models as model}
                                <tr><th scope="row" class="model">{model.name || 'Unknown model'}</th>{@render numbers(model)}</tr>
                            {/each}
                            {#if activity.pending}
                                <tr><td colspan="7">{fmt(activity.pending)} tokens awaiting a detailed log</td></tr>
                            {/if}
                        {/each}
                    </tbody>
                    <tfoot><tr><th scope="row">Course total</th>{@render numbers(course)}</tr></tfoot>
                </table>
            </div>
        </details>
    {/each}
</section>

<style>
    h3,h4 {font-weight:600; margin:1.2rem 0 .4rem}
    h3 {font-size:1.15rem}
    p {color:#475569; font-size:.9rem; margin:.6rem 0}
    button {background:#173f64; color:white; padding:.6rem 1rem; border-radius:.35rem; min-height:44px}
    details {border-block-end:1px solid #cbd5e1}
    summary {cursor:pointer; padding:.8rem 0; overflow-wrap:anywhere}
    .scroll {overflow-x:auto}
    table {font-size:.92rem; width:100%; margin-top:.8rem; border-collapse:collapse}
    th,td {padding:.6rem; text-align:right; font-variant-numeric:tabular-nums; border-bottom:1px solid #cbd5e1}
    th:first-child {text-align:left; overflow-wrap:anywhere; min-width:8rem}
    .activity, tfoot {background:#f1f5f9; font-weight:600}
    .model {padding-inline-start:1.5rem; font-weight:400}
</style>
