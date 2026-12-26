<script>
    import { onDestroy, onMount } from 'svelte';
    import { _ } from 'svelte-i18n';
    import axios from 'axios';
    import ContextBudget from './ContextBudget.svelte';
    import { budgetIssue } from './contextBudget';
    import { getApiUrl } from '$lib/config';
    import { renderMarkdownSafe } from '$lib/utils/sanitize';
    /** @type {{org?:string|null}} */
    let { org = null } = $props();
    const blank = () => ({provider:'', model:'', language_fallbacks:/** @type {Record<string,string>} */ ({}),utility_provider:'',utility_model:''});
    let settings = $state(blank());
    let pack = $state(/** @type {{version:string,summary:string,about:string}|null} */ (null));
    let showDetails = $state(false);
    let toolsReference = $state('');
    /** @type {string[]} */
    let warnings = $state([]);
    /** @type {Record<string,string[]>} */
    let models = $state({});
    /** @type {{provider?:string,model?:string}} */
    let inherited = $state({});
    /** @type {Record<string, string>|null} */
    let endpoints = $state(null);
    /** @type {import('./contextBudget').Budget|null} */
    let budget = $state(null);
    let providerKey = $derived(settings.provider || inherited?.provider || '');
    let destination = $derived({
        provider: providerKey,
        model: (settings.provider ? settings.model : inherited?.model || '').trim(),
        endpoint_id: endpoints?.[providerKey] || ''
    });
    let issue = $derived(budgetIssue(budget, destination));
    let loaded = $state(false);
    let hadBudget = $state(false);
    let loading = $state(true); let saving = $state(false); let error = $state(''); let saved = $state(false);
    const languages = {en:'English',es:'Español',ca:'Català',eu:'Euskara'};
    const endpoint = () => getApiUrl('/admin/org-admin/settings/aac') + (org ? `?org=${encodeURIComponent(org)}` : '');
    const headers = () => ({Authorization: `Bearer ${localStorage.getItem('userToken')}`});
    /** @param {unknown} reason */
    function errorMessage(reason) {
        if (typeof reason === 'object' && reason && 'response' in reason) {
            const response = /** @type {{data?:{detail?:unknown}}} */ (reason.response);
            if (typeof response?.data?.detail === 'string') return response.data.detail;
        }
        return reason instanceof Error ? reason.message : String(reason);
    }
    let isMounted = true;
    onDestroy(() => { isMounted = false; });
    onMount(() => { void load(); });
    async function load() {
        loading=true; error='';
        try { const {data} = await axios.get(endpoint(), {headers:headers()});
            if (!isMounted) return;
            settings = {...blank(),...data.settings}; models=data.models; inherited=data.inherited_model || {}; warnings=data.warnings || [];
            pack=data.pack || null; toolsReference=data.tools_reference || '';
            endpoints=data.context_endpoints ?? null;
            hadBudget=data.settings.context_budget != null;
            budget=data.settings.context_budget ?? null;
            loaded=true;
        } catch(e) { if (isMounted) error=errorMessage(e); } finally { if (isMounted) loading=false; }
    }
    /** @param {string} source @param {string} target */
    function setFallback(source, target) {
        const next={...settings.language_fallbacks};if(target)next[source]=target;else delete next[source];
        settings={...settings,language_fallbacks:next};saved=false;
    }
    async function save() {
        if (!loaded || saving || issue) return;
        saving=true;error='';saved=false;
        try {
            // Only clear a profile that was visible when this editor last loaded it.
            const payload = endpoints && (budget || hadBudget) ? {...settings, context_budget:budget} : settings;
            const {data}=await axios.put(endpoint(),payload,{headers:headers()});
            if (!isMounted) return;
            settings={...blank(),...data.settings};
            budget=data.settings.context_budget ?? null;
            hadBudget=budget !== null;
            if (data.context_endpoints) endpoints=data.context_endpoints;
            if (data.inherited_model) inherited=data.inherited_model;
            if (data.pack) pack=data.pack;
            warnings=data.warnings || [];
            saved=true;
        }
        catch(e) { if (isMounted) error=errorMessage(e); } finally {if (isMounted) saving=false;}
    }
</script>
<section class="my-6 rounded-lg border border-blue-200 bg-blue-50 p-6" aria-label={$_('aacSettings.settingsTitle')}>
    <h3 class="text-lg font-semibold">LAMB LEGATUS</h3>
    <p class="text-sm my-3">{$_('aacSettings.settingsIntro')}</p>
    {#if error}<p role="alert" class="text-red-700">{error}</p>{/if}
    {#each warnings as warning}<p role="alert" class="text-amber-800">{warning}</p>{/each}
    {#if loading}<p>{$_('aacSettings.loadingSettings')}</p>
    {:else if !loaded}
    <button type="button" class="rounded bg-blue-700 text-white px-4 py-2" onclick={load}>{$_('aacSettings.retrySettings')}</button>
    {:else}
    <fieldset class="min-w-0" disabled={saving}>
    <div class="grid sm:grid-cols-2 gap-4">
        <label>{$_('aacSettings.provider')}<select aria-label={$_('aacSettings.provider')} class="block w-full rounded border p-2" bind:value={settings.provider} onchange={() => {settings.model='';saved=false;}}>
            <option value="">{$_('aacSettings.useDefault')}</option>
            {#each Object.keys(models) as provider}<option value={provider}>{provider}</option>{/each}
            {#if settings.provider && !(settings.provider in models)}<option value={settings.provider}>{settings.provider} ({$_('aacSettings.notEnabled')})</option>{/if}
        </select></label>
        {#if settings.provider && !(models[settings.provider] || []).length}
        <label>{$_('aacSettings.model')}<input aria-label={$_('aacSettings.model')} class="block w-full rounded border p-2" bind:value={settings.model} oninput={() => saved=false} /></label>
        {:else}
        <label>{$_('aacSettings.model')}<select aria-label={$_('aacSettings.model')} class="block w-full rounded border p-2" bind:value={settings.model} disabled={!settings.provider} onchange={() => saved=false}>
            <option value="">{settings.provider ? $_('aacSettings.selectModel') : ([inherited.provider, inherited.model].filter(Boolean).join('/') || $_('aacSettings.orgDefault'))}</option>
            {#each models[settings.provider] || [] as model}<option value={model}>{model}</option>{/each}
            {#if settings.model && !(models[settings.provider] || []).includes(settings.model)}<option value={settings.model}>{settings.model} ({$_('aacSettings.savedSelection')})</option>{/if}
        </select></label>
        {/if}
    </div>
    {#if endpoints}
        <ContextBudget target={destination} value={budget} {issue} change={next => {budget=next; saved=false;}} />
    {/if}
    <h4 class="font-semibold mt-5">{$_('aacSettings.knowledgePack')}</h4>
    {#if pack}
        <div class="rounded border bg-white p-3 mt-2" data-guide-version={pack.version}>
            <code class="text-sm">{pack.version}</code>
            <p class="text-sm my-2">{pack.summary}</p>
            {#if pack.about}
                <button type="button" class="text-sm text-blue-800 underline" aria-expanded={showDetails}
                    onclick={() => showDetails = !showDetails}>{$_(showDetails ? 'aacSettings.hideVersion' : 'aacSettings.whatsInVersion')}</button>
                {#if showDetails}
                    <article class="pack-about prose prose-sm max-w-none mt-3 overflow-x-auto border-t pt-3" data-pack-about>{@html renderMarkdownSafe(pack.about, {breaks:false})}</article>
                {/if}
            {/if}
        </div>
    {/if}
    {#if toolsReference}
    <details class="mt-3 rounded border bg-white p-3">
        <summary class="cursor-pointer font-medium">{$_('aacSettings.toolsTitle')}</summary>
        <p class="my-2 text-sm text-gray-700">{$_('aacSettings.toolsIntro')}</p>
        <pre class="max-h-80 overflow-auto whitespace-pre-wrap text-xs">{toolsReference}</pre>
    </details>
    {/if}
    <h4 class="font-semibold mt-5">{$_('aacSettings.utilityTitle')}</h4>
    <p class="text-sm my-2">{$_('aacSettings.utilityIntro')}</p>
    <div class="grid sm:grid-cols-2 gap-4">
        <label>{$_('aacSettings.utilityProvider')}<select aria-label={$_('aacSettings.utilityProvider')} class="block w-full rounded border p-2" bind:value={settings.utility_provider} onchange={() => {settings.utility_model='';saved=false;}}>
            <option value="">{$_('aacSettings.disabled')}</option>{#each Object.keys(models) as provider}<option value={provider}>{provider}</option>{/each}
            {#if settings.utility_provider && !(settings.utility_provider in models)}<option value={settings.utility_provider}>{settings.utility_provider} ({$_('aacSettings.notEnabled')})</option>{/if}
        </select></label>
        {#if settings.utility_provider && !(models[settings.utility_provider] || []).length}
        <label>{$_('aacSettings.utilityModel')}<input aria-label={$_('aacSettings.utilityModel')} class="block w-full rounded border p-2" bind:value={settings.utility_model} oninput={() => saved=false} /></label>
        {:else}
        <label>{$_('aacSettings.utilityModel')}<select aria-label={$_('aacSettings.utilityModel')} class="block w-full rounded border p-2" bind:value={settings.utility_model} disabled={!settings.utility_provider} onchange={() => saved=false}>
            <option value="">{$_('aacSettings.selectModel')}</option>{#each models[settings.utility_provider] || [] as model}<option value={model}>{model}</option>{/each}
            {#if settings.utility_model && !(models[settings.utility_provider] || []).includes(settings.utility_model)}<option value={settings.utility_model}>{settings.utility_model} ({$_('aacSettings.savedSelection')})</option>{/if}
        </select></label>
        {/if}
    </div>
    <h4 class="font-semibold mt-5">{$_('aacSettings.languageSupport')}</h4>
    <p class="text-sm my-2">{$_('aacSettings.languageIntro')}</p>
    <div class="grid sm:grid-cols-2 gap-3">
        {#each Object.entries(languages) as [code,name]}
        <label>{name}<select aria-label={$_('aacSettings.fallback', {values:{name}})} class="block w-full rounded border p-2" value={settings.language_fallbacks[code] || ''} onchange={e => setFallback(code,e.currentTarget.value)}>
            <option value="">{$_('aacSettings.supported', {values:{name}})}</option>
            {#each Object.entries(languages).filter(([other]) => other!==code) as [other,label]}<option value={other}>{$_('aacSettings.unsupported', {values:{name:label}})}</option>{/each}
        </select></label>
        {/each}
    </div>
    </fieldset>
    <button type="button" class="mt-4 rounded bg-blue-700 text-white px-4 py-2 disabled:opacity-60" onclick={save} disabled={saving || !!issue || (!!settings.provider && !settings.model) || (!!settings.utility_provider && !settings.utility_model)}>{saving?$_('aacSettings.saving'):$_('aacSettings.saveSettings')}</button>
    {#if saved}<span role="status" class="ml-3 text-green-800">{$_('aacSettings.settingsSaved')}</span>{/if}
    {/if}
</section>

<style>
    .pack-about :global(table) { border-collapse: collapse; font-size: 0.85rem; }
    .pack-about :global(th), .pack-about :global(td) { border: 1px solid #d1d5db; padding: 0.3rem 0.5rem; text-align: left; vertical-align: top; }
    .pack-about :global(h2) { font-size: 1rem; font-weight: 600; margin: 0.9rem 0 0.3rem; }
    /* The typography styles print backticks around inline code; a guide name is shown without them. */
    .pack-about :global(code)::before, .pack-about :global(code)::after { content: none; }
</style>
