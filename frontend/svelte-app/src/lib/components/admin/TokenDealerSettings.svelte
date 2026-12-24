<script lang="ts">
    import { _, locale } from '$lib/i18n';
    import type { Usage } from './usageCsv.js';
    type Policy = {
        enabled: boolean; teacher_interval_tokens:number; default_model:string; teacher_allowance_tokens: number | null;
        notice_retention: string; notice_contact: string;
        teacher_allowances: Record<string,number>; models: string[]; slot_minutes:number; margin_minutes:number; timezone:string;
    };
    type Settings = Policy & {
        can_edit_infrastructure:boolean; can_edit_timezone:boolean; public_url:string; public_url_from_environment:boolean;
        proxy_url?:string; proxy_configured:boolean; proxy_admin_key_set?:boolean;
        infrastructure_from_environment?:Record<string,boolean>;
    };
    type View = { settings: Settings; proxy_models?:string[]; proxy_status?:string };
    type Form = Omit<Policy,'teacher_allowances'|'teacher_allowance_tokens'> & { teacher_allowance_tokens:number|undefined };
    import { onMount } from 'svelte';
    import UsageReport from './UsageReport.svelte';
    import { getTokenDealerSettings, saveTokenDealerSettings, getTokenDealerUsage } from '$lib/services/tokenDealerService';
    let {org = null}: {org?:string|null} = $props();
    let status = $state<View|null>(null), usage = $state<Usage|null>(null);
    let form = $state<Form>({enabled:false, teacher_interval_tokens:10000000, default_model:'', teacher_allowance_tokens:undefined, notice_retention:'', notice_contact:'', models:[], slot_minutes:10, margin_minutes:15, timezone:'Europe/Madrid'});
    let exceptions = $state<{email:string, tokens:number}[]>([]);
    let infra = $state({proxy_url:'', public_url:'', proxy_admin_key:''});
    let busy = $state(false);
    let error = $state<{ action: 'load' | 'save'; message?: string } | null>(null);
    let notice = $state<{ count: number; pinned: boolean } | null>(null);
    let existingActivities = $derived((usage?.teachers || []).reduce((n, t) => n + t.activities.length, 0));
    const formatter = $derived(new Intl.NumberFormat($locale || 'en'));
    const fmt = (n: number | null) => n == null ? $_('modelAccess.access.unlimited') : formatter.format(n);
    function fill(s:View) {
        status = s;
        const v = s.settings;
        form = {enabled:v.enabled, teacher_interval_tokens:v.teacher_interval_tokens, default_model:v.default_model || '', teacher_allowance_tokens:v.teacher_allowance_tokens ?? undefined,
                notice_retention:v.notice_retention || '', notice_contact:v.notice_contact || '',
                models:[...v.models], slot_minutes:v.slot_minutes, margin_minutes:v.margin_minutes ?? 15, timezone:v.timezone};
        exceptions = Object.entries(v.teacher_allowances).map(([email, tokens]) => ({email, tokens}));
        infra = {proxy_url:v.proxy_url || '', public_url:v.public_url || '', proxy_admin_key:''};
    }
    let loadingUsage = $state(false), usageError = $state(false);
    async function loadUsage() {
        loadingUsage = true;
        usageError = false;
        try {
            usage = await getTokenDealerUsage(org);
        } catch {
            usageError = true;
        } finally {
            loadingUsage = false;
        }
    }
    async function load() {
        fill(await getTokenDealerSettings(org));
        await loadUsage();
    }
    onMount(() => {
        load().catch(e => {
            error = { action: 'load', message: e instanceof Error ? e.message : undefined };
        });
    });
    let modelChoices = $derived([...new Set([...(status?.proxy_models || []), ...form.models])].sort());
    function toggleModel(m:string) {
        form.models = form.models.includes(m) ? form.models.filter(x => x !== m) : [...form.models, m];
        if (!form.models.includes(form.default_model)) form.default_model = form.models[0] || '';
    }
    async function save(event:SubmitEvent) {
        event.preventDefault();
        if (!status || busy) return;
        busy = true; error = null; notice = null;
        const {timezone, ...changes} = form;
        const body = {...changes, ...(status.settings.can_edit_timezone ? {timezone} : {}), teacher_allowance_tokens: form.teacher_allowance_tokens ?? null,
            slot_minutes:Number(form.slot_minutes),
            margin_minutes:Number(form.margin_minutes),
            teacher_allowances:Object.fromEntries(exceptions.filter(x => x.email.trim()).map(x => [x.email.trim(), Number(x.tokens)]))};
        if (status.settings.can_edit_infrastructure) Object.assign(body, infra);
        try {
            const pinned = status.settings.can_edit_infrastructure &&
                Object.entries(status.settings.infrastructure_from_environment || {}).some(([k, fromEnv]) => fromEnv && (k === 'proxy_url' || k === 'public_url') && infra[k]);
            fill(await saveTokenDealerSettings(body, org));
            await loadUsage();
            notice = { count: existingActivities, pinned };
        } catch (e) {
            error = { action: 'save', message: e instanceof Error ? e.message : undefined };
        } finally {
            busy = false;
        }
    }
</script>
<section aria-label={$_('modelAccess.access.region')} data-testid="token-dealer-settings">
    {#if error}
        <p role="alert" class="error">
            {error.message || (error.action === 'load' ? $_('modelAccess.access.loadError') : $_('modelAccess.access.saveError'))}
        </p>
    {/if}
    {#if notice}
        <p role="status" class="notice">
            {$_('modelAccess.access.saved')}
            {#if notice.count}{$_('modelAccess.access.existing', { values: { count: notice.count } })}{/if}
            {#if notice.pinned}{$_('modelAccess.access.pinned')}{/if}
        </p>
    {/if}
    {#if status}
        <div class="card">
            <h2>{$_('modelAccess.access.title')}</h2>
            <p>{$_('modelAccess.access.intro')}</p>
            <dl class="facts">
                <dt>{$_('modelAccess.access.proxy')}</dt>
                <dd data-testid="proxy-status">
                    {#if !status.settings.proxy_configured || status.proxy_status === 'not connected'}
                        {$_('modelAccess.access.disconnected')}
                    {:else if status.proxy_status === 'reachable'}
                        {$_('modelAccess.access.connected')}
                    {:else if status.proxy_status === 'unreachable'}
                        {$_('modelAccess.access.unreachable')}
                    {:else}
                        {status.proxy_status || $_('modelAccess.access.unknown')}
                    {/if}
                </dd>
                <dt>{$_('modelAccess.access.address')}</dt><dd>{status.settings.public_url || $_('modelAccess.access.unset')}{#if status.settings.public_url} <span class="help">({status.settings.public_url_from_environment ? $_('modelAccess.access.defaultAddress') : $_('modelAccess.access.orgAddress')})</span>{/if}</dd>
                <dt>{$_('modelAccess.access.served')}</dt><dd>{status.proxy_models ? status.proxy_models.join(', ') || $_('modelAccess.access.none') : $_('modelAccess.access.unknown')}</dd>
            </dl>
        </div>
        <form class="card" onsubmit={save}>
            {#if status.settings.can_edit_infrastructure}
                <h3>{$_('modelAccess.access.connection')} <span class="tag">{$_('modelAccess.access.admin')}</span></h3>
                <p class="help">{$_('modelAccess.access.where')}</p>
                <label>{$_('modelAccess.access.proxyUrl')}<input name="proxy_url" bind:value={infra.proxy_url} placeholder="http://litellm:4000" disabled={busy} /></label>
                <label>{$_('modelAccess.access.publicUrl')}<input name="public_url" bind:value={infra.public_url} placeholder="https://llm.example.edu/v1" disabled={busy} /></label>
                <label>{$_('modelAccess.access.key')}<input name="proxy_admin_key" type="password" autocomplete="new-password" bind:value={infra.proxy_admin_key}
                    placeholder={status.settings.proxy_admin_key_set ? $_('modelAccess.access.keySet') : $_('modelAccess.access.unset')} disabled={busy} /></label>
            {/if}
            <h3>{$_('modelAccess.access.notice')}</h3>
            <p class="help">{$_('modelAccess.access.noticeHelp')}</p>
            <label>{$_('modelAccess.access.retention')}
                <textarea rows="3" maxlength="600" bind:value={form.notice_retention} disabled={busy}></textarea>
                <span class="help">{$_('modelAccess.access.retentionHint')}</span>
            </label>
            <label>{$_('modelAccess.access.contact')}
                <input type="text" maxlength="200" bind:value={form.notice_contact} disabled={busy} />
                <span class="help">{$_('modelAccess.access.contactHint')}</span>
            </label>
            <h3>{$_('modelAccess.access.policy')}</h3>
            <label class="check"><input type="checkbox" name="enabled" bind:checked={form.enabled} disabled={busy} /> {$_('modelAccess.access.enable')}</label>
            <label>{$_('modelAccess.access.teacherInterval')}
                <input name="teacher_interval_tokens" type="number" min="0" step="1" required bind:value={form.teacher_interval_tokens} disabled={busy} /></label>
            <label>{$_('modelAccess.access.limit')}
                <input name="teacher_allowance_tokens" type="number" min="0" step="1" required bind:value={form.teacher_allowance_tokens} disabled={busy} />
                <span class="help">{$_('modelAccess.access.limitHelp')}</span></label>
            <div class="exceptions"><span class="label">{$_('modelAccess.access.exceptions')}</span>
                <p class="help">{$_('modelAccess.access.exceptionHelp')}</p>
                {#each exceptions as row, i}
                    <div class="row"><input aria-label={$_('modelAccess.access.email')} type="email" bind:value={row.email} placeholder="teacher@example.edu" disabled={busy} />
                        <input aria-label={$_('modelAccess.access.tokens')} type="number" min="0" step="1" required bind:value={row.tokens} disabled={busy} />
                        <button type="button" class="secondary" onclick={() => exceptions = exceptions.filter((_, j) => j !== i)}>{$_('modelAccess.access.remove')}</button></div>
                {/each}
                <button type="button" class="secondary" onclick={() => exceptions = [...exceptions, {email:'', tokens:0}]} disabled={busy}>{$_('modelAccess.access.add')}</button>
            </div>
            <fieldset><legend>{$_('modelAccess.access.models')}</legend>
                {#each modelChoices as m}
                    <label class="check"><input type="checkbox" checked={form.models.includes(m)} onchange={() => toggleModel(m)} disabled={busy} /> {m}</label>
                {:else}<p class="help">{$_('modelAccess.access.emptyModels')}</p>{/each}
            </fieldset>
            {#if form.models.length}
                <label>{$_('modelAccess.access.defaultGatewayModel')}
                    <select name="default_model" bind:value={form.default_model} disabled={busy}>
                        {#each form.models as m}<option value={m}>{m}</option>{/each}
                    </select>
                </label>
            {/if}
            <div class="two">
                <label>{$_('modelAccess.access.slot')}<select name="slot_minutes" bind:value={form.slot_minutes} disabled={busy}>
                    {#each [5, 10, 15, 20, 30, 60] as m}<option value={m}>{$_('modelAccess.access.minutes', { values: { count: m } })}</option>{/each}</select>
                    <span class="help">{$_('modelAccess.access.refill')}</span></label>
                <label>{$_('modelAccess.access.timezone')}<input name="timezone" bind:value={form.timezone} placeholder="Europe/Madrid" disabled={busy || !status.settings.can_edit_timezone} /></label>
            </div>
            <label>{$_('modelAccess.access.margin')}
                <input type="number" name="margin_minutes" min="0" max="1440" step="1" required bind:value={form.margin_minutes} disabled={busy} />
            </label>
            {#if existingActivities}
                <p class="help" data-testid="existing-activities-note">
                    {$_('modelAccess.access.existing', { values: { count: existingActivities } })}
                </p>
            {/if}
            <button disabled={busy}>{$_('modelAccess.access.save')}</button>
        </form>
        <button type="button" class="secondary" disabled={loadingUsage || busy} onclick={loadUsage}>{loadingUsage ? $_('modelAccess.access.loading') : $_('modelAccess.access.refresh')}</button>
        {#if usageError}
            <p class="error" role="alert">{usage ? $_('modelAccess.access.staleUsage') : $_('modelAccess.access.loadUsageError')}</p>
        {/if}
        {#if usage}
            <div class="card" data-testid="token-dealer-usage">
                {#if usage.courses?.length}<UsageReport {usage} />{/if}
                <h3>{$_('modelAccess.access.byTeacher')}</h3>
                {#if usage.teachers.length === 0}<p class="help">{$_('modelAccess.access.empty')}</p>{:else}
                <div class="scroll"><table><thead><tr><th>{$_('modelAccess.access.teacher')}</th><th>{$_('modelAccess.access.allowance')}</th><th>{$_('modelAccess.access.intervalUsed')}</th><th>{$_('modelAccess.access.used')}</th><th>{$_('modelAccess.access.activities')}</th></tr></thead>
                    <tbody>{#each usage.teachers as t}
                        <tr><td>{t.name}<br /><span class="help">{t.email}</span></td><td>{fmt(t.allowance)}</td><td>{fmt(t.interval_used)}</td><td>{fmt(t.used)}</td>
                            <td>
                        {#each t.activities as a}
                            <div>
                                {a.name}{a.course ? ` · ${a.course}` : ''} ·
                                {$_('modelAccess.access.students', { values: { count: a.students } })} ·
                                {$_('modelAccess.access.consumed', { values: { count: a.used } })}
                                {#if a.refused} · {$_('modelAccess.access.failed', { values: { count: a.refused } })}{/if}
                                {#if a.override === 'open'} ({$_('modelAccess.access.open')})
                                {:else if a.override === 'closed'} ({$_('modelAccess.access.closed')}){/if}
                            </div>
                        {/each}
                    </td>
                </tr>
                    {/each}</tbody></table></div>
                <p class="help">{$_('modelAccess.access.totals')}</p>
                {/if}
            </div>
        {/if}
    {/if}
</section>
<style>
    h2{font-size:1.3rem;font-weight:600}h3{font-size:1.1rem;font-weight:600;margin-top:1.2rem}p{margin:.6rem 0}
    .card{border:1px solid #cbd5e1;border-radius:.6rem;padding:1.25rem;margin:1.5rem 0;background:white}
    label{display:flex;flex-direction:column;gap:.4rem;margin:1rem 0;font-weight:500}.check{flex-direction:row;align-items:flex-start;gap:.6rem}
    .option{margin:.6rem 0}fieldset{margin:1rem 0}legend{font-weight:500;margin-bottom:.3rem}
    input:not([type=checkbox]):not([type=radio]),select,textarea{border:1px solid #94a3b8;border-radius:.3rem;padding:.6rem;width:100%;background:white}
    button{background:#173f64;color:white;padding:.6rem 1rem;border-radius:.35rem;min-height:44px;margin:.3rem 0}button:disabled{opacity:.55}
    button.secondary{background:white;color:#173f64;border:1px solid #173f64;min-height:36px;padding:.3rem .8rem}
    .help{color:#475569;font-weight:400;font-size:.9rem}.tag{font-size:.75rem;background:#e2e8f0;border-radius:.3rem;padding:.1rem .4rem;font-weight:500}
    .facts{display:grid;grid-template-columns:max-content 1fr;gap:.3rem 1rem;margin-top:.8rem}.facts dt{font-weight:500}
    .exceptions .row{display:grid;grid-template-columns:2fr 1fr auto;gap:.5rem;align-items:center;margin:.4rem 0}.label{font-weight:500}
    .two{display:grid;grid-template-columns:1fr 1fr;gap:1rem}
    table{width:100%;border-collapse:collapse;margin-top:.6rem}th,td{text-align:left;padding:.5rem;border-bottom:1px solid #e2e8f0;vertical-align:top}
    .card {min-width:0; overflow-wrap:anywhere}
    .scroll {overflow-x:auto}
    .facts dd, .row input, .two label, select {min-width:0}
    @media (max-width:640px) {
        .facts, .two, .exceptions .row {grid-template-columns: minmax(0, 1fr)}
        .facts dt {margin-top:.5rem}
        button {max-width:100%}
    }
    .error{color:#991b1b;background:#fee2e2;padding:1rem}.notice{color:#166534;background:#dcfce7;padding:1rem}
</style>
