<script>
    import { onMount, tick } from 'svelte';
    let { hideFloatingLauncher = false } = $props();
    import { get } from 'svelte/store';
    import { user } from '$lib/stores/userStore';
    import { locale, _ } from '$lib/i18n';
    import { sidebarOpen, sidebarWidth, sidebarMobile, frontendDestination, sidebarBusy, activeTabId, startupSessions, showSession, resetSidebar } from '$lib/stores/aacStore.svelte';
    import { createSession, getSessions } from '$lib/services/aacService';
    import { sidebarSize } from '$lib/utils/aacLayout';
    import AacTerminal from './AacTerminal.svelte';
    import AacAdminReminder from './AacAdminReminder.svelte';
    import { goto } from '$app/navigation';
    import { base } from '$app/paths';
    import { listScenarios, selectedScenario } from '$lib/services/learningScenarios';
    import { scenarioText } from '$lib/utils/learningScenarioText';
    let scenarioLabels = $derived(scenarioText($locale));
    let scenarioPicker = $state(false);
    let scenarioData = $state({scenarios:[], default_id:null}); let choice = $state('');
    /** @type {{scenario?: {id?: string, title: string} | null, unavailable?: boolean} | null} */
    let selection = $state(null);
    async function refreshSelection() { const id=$activeTabId; if(!id) { selection=null; return; } try { const result=await selectedScenario(id); if(id===$activeTabId) selection=result; } catch (_) { selection=null; } }
    $effect(()=>{ const id=$activeTabId; selection=null; if(id) void refreshSelection(); });
    /** @param {string | null} [id] */
    async function openScenarios(id = null) {
        error='';
        try {
            await goto(`${base}/learning-scenarios${id ? `?id=${encodeURIComponent(id)}&aacTab=view` : ''}`);
            history=false; scenarioPicker=false;
            if ($sidebarMobile) hide();
        } catch(e) { error=e.message; }
    }
    async function chooseConversation() {
        if ($sidebarBusy || creating) return;
        creating=true; error='';
        try { scenarioData=await listScenarios(); if(scenarioData.scenarios.length) { choice=scenarioData.default_id ? 'default':''; scenarioPicker=true; history=false; } else { creating=false; await newConversation(); } }
        catch(e) { error=e.message; } finally { creating=false; }
    }
    let history = $state(false);
    let historyLoading = $state(false);
    let historyFailed = $state(false);
    let historyRequest = 0;
    let sessions = $state([]);
    let error = $state('');
    let creating = $state(false);
    let filter = $state('');
    /** @type {string | null} */
    let owner = null;
    /** @type {HTMLElement | undefined} */
    let panel;
    /** @type {HTMLButtonElement | undefined} */
    let backButton;
    let ratio = $state(.35); let viewport = $state(1500);
    let limits = $derived(sidebarSize(viewport, ratio));
    let dragging = $state(false);
    /** @type {HTMLElement | null} */
    let opener = null;
    function resize() {
        viewport = window.innerWidth;
        const size = sidebarSize(viewport, ratio);
        sidebarWidth.set(size.width); sidebarMobile.set(size.mobile);
        const visual = window.visualViewport;
        panel?.style.setProperty('--aac-height', (visual?.height || window.innerHeight) + 'px');
        panel?.style.setProperty('--aac-top', (visual?.offsetTop || 0) + 'px');
    }
    function setWidth(width) {
        const size = sidebarSize(viewport, width / viewport);
        ratio = size.width / viewport;
        sidebarWidth.set(size.width);
        try { localStorage.setItem('lamb-agent-width-ratio', String(ratio)); } catch (_) {}
    }
    function startDrag(event) {
        if (event.button !== 0) return;
        event.preventDefault(); dragging = true;
        event.currentTarget.setPointerCapture(event.pointerId);
    }
    function moveDrag(event) { if (dragging) setWidth(viewport - event.clientX); }
    function endDrag() { dragging = false; }
    function resizeKeys(event) {
        const steps = {ArrowLeft: 24, ArrowRight: -24};
        if (event.key in steps) { event.preventDefault(); setWidth($sidebarWidth + steps[event.key]); }
        else if (event.key === 'Home' || event.key === 'End') { event.preventDefault(); setWidth(event.key === 'Home' ? limits.min : limits.max); }
    }
    function hide() {
        sidebarOpen.set(false);
        void tick().then(() => {
            const target = opener?.isConnected && opener !== document.body && !panel?.contains(opener) ? opener : document.querySelector('[data-legatus-launcher]');
            if (target instanceof HTMLElement) target.focus();
        });
    }
    function panelKeys(event) {
        if (panel?.querySelector('dialog[open]')) return;
        if (event.key === 'Escape') { event.preventDefault(); hide(); }
        if (!panel || !$sidebarMobile || event.key !== 'Tab') return;
        const nodes = [...panel.querySelectorAll('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]')].filter(el => el instanceof HTMLElement && el.getClientRects().length);
        const first = nodes[0], last = nodes.at(-1);
        if (event.shiftKey && document.activeElement === first && last instanceof HTMLElement) { event.preventDefault(); last.focus(); }
        if (!event.shiftKey && document.activeElement === last && first instanceof HTMLElement) { event.preventDefault(); first.focus(); }
    }
    $effect(() => {
        if (!$sidebarOpen || !$sidebarMobile) return;
        opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
        const overflow = document.body.style.overflow;
        document.body.style.overflow = 'hidden';
        void tick().then(() => { if ($sidebarOpen && $sidebarMobile) backButton?.focus(); });
        return () => { document.body.style.overflow = overflow; if (opener?.isConnected) opener.focus(); };
    });
    onMount(() => {
        try { const saved = Number(localStorage.getItem('lamb-agent-width-ratio')); if (saved >= .25 && saved <= .55) ratio = saved; } catch (_) {}
        const startRequest = () => { sidebarOpen.set(true); void chooseConversation(); };
        window.addEventListener('aac-new-conversation', startRequest);
        resize(); window.addEventListener('resize', resize);
        window.visualViewport?.addEventListener('resize', resize);
        window.visualViewport?.addEventListener('scroll', resize);
        let wasBusy=false;
        const stopBusy=sidebarBusy.subscribe(value=>{if(wasBusy && !value) void refreshSelection(); wasBusy=value;});
        const unsubscribe = user.subscribe(value => {
            if (owner && owner !== value.token) {
                historyRequest++;
                sessions = [];
                filter = '';
                history = historyLoading = historyFailed = false;
                error = '';
                resetSidebar();
            }
            owner = value.token;
        });
        return () => { historyRequest++; stopBusy(); window.removeEventListener('aac-new-conversation', startRequest); unsubscribe(); window.removeEventListener('resize', resize); window.visualViewport?.removeEventListener('resize', resize); window.visualViewport?.removeEventListener('scroll', resize); };
    });
    async function newConversation(learningScenarioId = null) {
        if ($sidebarBusy || creating) return;
        creating = true; error = '';
        try {
            const language = { en: 'English', es: 'Spanish', ca: 'Catalan', eu: 'Basque' }[$locale] || 'English';
            const s = await createSession({ context: { language }, learningScenarioId });
            showSession(s.id, s.title || 'LAMB LEGATUS', null, null, false);
            history = false; scenarioPicker=false;
        } catch (e) { error = e.message; }
        finally { creating = false; }
    }
    async function showHistory() {
        const request = ++historyRequest;
        scenarioPicker = false;
        history = true;
        error = '';
        historyLoading = true;
        historyFailed = false;
        sessions = [];
        try {
            const rows = await getSessions();
            if (request === historyRequest) sessions = rows;
        } catch {
            if (request === historyRequest) historyFailed = true;
        } finally {
            if (request === historyRequest) historyLoading = false;
        }
    }
    function resume(s) {
        if (showSession(s.id, s.display_title || s.title, s.assistant_id, s.skill_id)) history = false;
    }
</script>

{#if !$sidebarOpen && !hideFloatingLauncher}
{/if}
<!-- svelte-ignore a11y_no_noninteractive_element_interactions (Panel-level Escape and mobile focus containment) -->
<aside bind:this={panel} class="aac-sidebar" class:hidden={!$sidebarOpen} style:width={$sidebarWidth + 'px'} aria-label="LAMB LEGATUS" onkeydown={panelKeys}>
    {#if !$sidebarMobile}
    <!-- svelte-ignore a11y_no_noninteractive_tabindex a11y_no_noninteractive_element_interactions (An adjustable ARIA separator is keyboard operable) -->
    <div class="divider" class:dragging role="separator" aria-label={$_('legatusPanel.resize')} aria-orientation="vertical" aria-valuemin={Math.round(limits.min)} aria-valuemax={Math.round(limits.max)} aria-valuenow={Math.round($sidebarWidth)} tabindex="0" onpointerdown={startDrag} onpointermove={moveDrag} onpointerup={endDrag} onlostpointercapture={endDrag} onkeydown={resizeKeys}></div>
    {/if}
    <header>
        <strong>LAMB LEGATUS</strong>
        <button onclick={chooseConversation} disabled={$sidebarBusy || creating}>{$_('legatusPanel.newConversation')}</button>
        <button onclick={showHistory} disabled={$sidebarBusy || creating}>{$_('legatusPanel.history')}</button>
        <button onclick={()=>openScenarios()} disabled={creating}>{scenarioLabels.plural}</button>
        <button bind:this={backButton} class="close-panel" onclick={hide} aria-label={$sidebarMobile ? $_('legatusPanel.backToLamb') : $_('legatusPanel.hide')} title={$sidebarMobile ? $_('legatusPanel.backToLamb') : $_('legatusPanel.close')}>{$sidebarMobile ? $_('legatusPanel.backToLamb') : "✕"}</button>
    </header>
    {#if $sidebarMobile && $frontendDestination}
    <button class="destination" onclick={hide}>{#if $frontendDestination.resource === 'learning-scenario'}{scenarioLabels.singular}: {selection?.scenario?.title || ''}{:else}{$_('legatusPanel.openInLamb')}: {$frontendDestination.resource} {$frontendDestination.id} {$frontendDestination.tab}{/if}</button>
    {/if}
    <AacAdminReminder />
    {#if error}<p role="alert" class="error">{error}</p>{/if}
    {#if $activeTabId && !scenarioPicker}<button class="destination" onclick={()=>openScenarios(selection?.scenario?.id)}>{scenarioLabels.singular}: {selection?.scenario?.title || (selection?.unavailable ? scenarioLabels.unavailable : scenarioLabels.none)}</button>{/if}
    {#if scenarioPicker}
        <section class="history scenario-picker"><h2>{scenarioLabels.select}</h2>
        <select aria-label={scenarioLabels.select} bind:value={choice}>
            <option value="">{scenarioLabels.empty}</option>
            {#if scenarioData.default_id}<option value="default">{scenarioLabels.default}: {scenarioData.scenarios.find(s=>s.id===scenarioData.default_id)?.title}</option>{/if}
            {#each scenarioData.scenarios as scenario}<option value={scenario.id}>{scenario.title}</option>{/each}
        </select>
        <div class="scenario-actions"><button class="scenario-start" disabled={creating} onclick={()=>newConversation(choice || null)}>{scenarioLabels.start}</button>
        <button class="scenario-cancel" disabled={creating} onclick={()=>scenarioPicker=false}>{scenarioLabels.cancel}</button></div></section>
    {:else if history && historyFailed}
        <section class="history">
            <p role="alert">{$_('aacSettings.historyLoadError')}</p>
            <div class="history-heading">
                <button onclick={showHistory}>{$_('aacSettings.retryHistory')}</button>
                <button onclick={() => history = false}>{$_('common.back')}</button>
            </div>
        </section>
    {:else if history}
    <section class="history">
        <div class="history-heading"><h2>{$_('legatusPanel.historyTitle')}</h2><button onclick={() => history = false}>{$_('legatusPanel.back')}</button></div>
        <input aria-label={$_('legatusPanel.search')} placeholder={$_('legatusPanel.search')} bind:value={filter} />
        {#if historyLoading}<p role="status">{$_('legatusPanel.loadingHistory')}</p>{/if}
        {#each sessions.filter(s => `${s.display_title || s.title || ''} ${s.summary || ''}`.toLowerCase().includes(filter.toLowerCase())) as s}
            <button class="history-item" onclick={() => resume(s)}><strong>{s.display_title || s.title || $_('legatusPanel.untitled')}</strong>{#if s.summary}<span class="summary">{s.summary}</span>{/if}<small>{s.updated_at?.slice(0, 16).replace('T', ' ')}</small></button>
        {/each}
        {#if !historyLoading && !sessions.length}<p>{$_('legatusPanel.empty')}</p>{/if}
    </section>
    {/if}
    <div class="terminal" class:hidden={history || scenarioPicker}>
        {#if $activeTabId}
            {#key $activeTabId}
                <AacTerminal sessionId={$activeTabId} resumed={!$startupSessions.has($activeTabId)} skillStartup={$startupSessions.has($activeTabId)} />
            {/key}
        {:else}
            <div class="welcome">
                <h2>{$_('legatusPanel.welcome')}</h2>
                <p>{$_('legatusPanel.intro')}</p>
                <button onclick={chooseConversation} disabled={creating}>{$_('legatusPanel.start')}</button>
                <button onclick={showHistory}>{$_('legatusPanel.openHistory')}</button>
            </div>
        {/if}
    </div>
</aside>
<style>
.aac-sidebar { position: fixed; right: 0; top: var(--aac-top, 0px); height: var(--aac-height, 100dvh); width: 440px; max-width: 100vw; z-index: 45; display: flex; flex-direction: column; background: white; border-left: 1px solid #d6e0ea; box-shadow: -8px 0 32px #173f6410; }
header { flex-wrap: wrap; flex-shrink: 0; display: flex; align-items: center; gap: 12px; padding: 16px 12px; border-bottom: 1px solid #d6e0ea; color: #173f64; }
header strong { margin-right: auto; font-size: 13px; white-space: nowrap; }
.summary { font-size: 12px; line-height: 1.5; color: #475569; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
button { cursor: pointer; font-size: 13px; }
.close-panel { display: inline-flex; align-items: center; justify-content: center; min-width: 36px; height: 36px; padding: 0 10px; font-size: 20px; line-height: 1; color: #173f64; border: 1px solid #cad8e5; border-radius: 6px; background: #f4f8fb; } .close-panel:hover { background: #e2ecf5; }
@media (max-width: 919px) { .close-panel { font-size: 14px; font-weight: 600; } } button:disabled { opacity: .5; cursor: default; } button:focus-visible { outline: 2px solid #2271b3; outline-offset: 3px; }
.terminal { flex: 1; min-height: 0; overflow: hidden; } .hidden { display: none; }
.history { flex: 1; overflow: auto; padding: 18px; } .history-heading { display: flex; justify-content: space-between; margin-bottom: 16px; }
.scenario-picker h2 {margin-bottom:12px;}
.scenario-actions {display:flex;flex-wrap:wrap;gap:12px;margin-top:20px;}
.scenario-actions button {min-height:44px;padding:10px 18px;border-radius:8px;font-weight:600;}
.scenario-start {background:#173f64;color:white;border:1px solid #173f64;}
.scenario-cancel {background:white;color:#173f64;border:1px solid #94a3b8;}
.history select {width:100%;min-width:0;padding:10px;border:1px solid #cad8e5;}
.history input { width: 100%; border: 1px solid #d6e0ea; border-radius: 8px; padding: 10px; }
.history-item { display: flex; flex-direction: column; text-align: left; gap: 6px; padding: 14px 8px; border-bottom: 1px solid #edf1f5; width: 100%; }
.history-item:hover { background: #f2f6fa; } small { color: #62758a; } .welcome { padding: 32px; display: grid; gap: 20px; } .welcome button { padding: 12px; border: 1px solid #d6e0ea; border-radius: 8px; } h2 { font-weight: 600; } .error { color: #a12727; padding: 12px; }
.divider { position: absolute; left: -6px; top: 0; bottom: 0; width: 12px; cursor: col-resize; touch-action: none; z-index: 2; }
.divider::after { content: ''; position: absolute; left: 5px; top: 0; bottom: 0; width: 2px; background: #94a3b8; }
.divider:hover::after, .divider.dragging::after, .divider:focus-visible::after { background: #2271b3; width: 4px; }
.divider:focus-visible { outline: 2px solid #2271b3; }
.destination { padding: 10px; background: #e8f2fc; color: #173f64; border-bottom: 1px solid #cad8e5; }
@media (max-width: 919px) { .aac-sidebar { width: 100%; padding-bottom: env(safe-area-inset-bottom); } header strong { flex: 1 0 100%; } }
</style>
