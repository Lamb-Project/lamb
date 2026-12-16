<script lang="ts">
    import { locale } from 'svelte-i18n';
    import { apiJson } from '$lib/services/apiClient';
    import { workspaceText } from '$lib/utils/moodleChartWorkspaceText';

    type Chart = {chart_id:string; title:string; course_name:string; as_of:string; timezone:string};
    let { chart, onDeleted, disabled = false }: {chart: Chart; onDeleted:(id:string) => void; disabled?:boolean} = $props();
    let dialog = $state<HTMLDialogElement>();
    let removing = $state(false);
    let failed = $state(false);
    const text = $derived(workspaceText($locale));
    const uid = $props.id();
    const date = $derived(new Intl.DateTimeFormat($locale || 'en', {
        dateStyle:'medium',timeStyle:'short',timeZone:chart.timezone
    }).format(new Date(chart.as_of)));

    async function remove() {
        if (disabled || removing) return;
        failed = false;
        removing = true;
        const id = chart.chart_id;
        try {
            const response = await apiJson('/moodle/charts/' + encodeURIComponent(id), {method:'DELETE'});
            if (response?.chart_id !== id || response?.status !== 'deleted') {
                failed = true;
                return;
            }
        } catch {
            failed = true;
            return;
        } finally {
            removing = false;
        }
        dialog?.close();
        onDeleted(id);
    }
</script>

<button type="button" class="danger" data-delete-chart={chart.chart_id} disabled={disabled || removing}
    onclick={() => { failed = false; dialog?.showModal(); }}>{text.remove}</button>
<dialog bind:this={dialog} aria-labelledby={uid} aria-describedby={uid + '-info'}
    oncancel={e => { if (removing) e.preventDefault(); }}>
    <h2 id={uid}>{text.question}</h2>
    <div id={uid + '-info'}>
        <strong>{chart.title}</strong>
        <span>{chart.course_name}</span>
        <time datetime={chart.as_of}>{date} · {chart.timezone}</time>
        <p>{text.warning}</p>
    </div>
    {#if failed}<p role="alert">{text.failed}</p>{/if}
    <footer>
        <button type="button" disabled={removing} onclick={() => dialog?.close()}>{text.cancel}</button>
        <button type="button" class="danger solid" data-confirm-chart-delete disabled={disabled || removing} onclick={remove}>
            {removing ? text.removing : text.remove}
        </button>
    </footer>
</dialog>

<style>
    dialog { margin: auto; width: min(94vw, 29rem); max-height: 90dvh; padding: 1.4rem; border: 0; border-radius: .75rem; background: white; color:#172b40; overflow-wrap:anywhere; }
    dialog::backdrop {background: rgb(14 35 50 / 48%);}
    h2 {font-size:1.2rem; font-weight:650; margin-bottom:1rem}
    strong, span, time {display:block}
    time {color:#46566c; margin-top:.3rem}
    p {margin-top:1rem}
    footer {display:flex;flex-wrap:wrap;justify-content:flex-end;gap:.7rem;margin-top:1.5rem}
    button {border:1px solid #2463a1;color:#173f64;border-radius:6px;padding:10px;min-height:44px}
    .danger, [role='alert'] {border-color:#aa3133;color:#932326}
    .solid {background:#932326;color:white}
    button:disabled {opacity:.55}
    button:focus-visible {outline:3px solid #2463a1;outline-offset:3px}
</style>
