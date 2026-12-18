<script>
    import { onDestroy, onMount } from 'svelte';
    import { _ } from '$lib/i18n';
    import { getSessions, deleteSession } from '$lib/services/aacService';
    import { openTab } from '$lib/stores/aacStore.svelte';
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    import { goto } from '$app/navigation';

    /** @typedef {import('$lib/services/aacService').AacSession & {
     *     skill_id?: string, turn_count?: number, tool_calls?: number, tool_errors?: number
     * }} HistoryRow */
    /** @type {HistoryRow[]} */
    let sessions = $state([]);
    let loading = $state(true);
    let filter = $state('all');
    let skillFilter = $state('');
    let search = $state('');

    // --- Delete Session Confirmation Modal ---
    let showDeleteModal = $state(false);
    let deleteFailed = $state(false);
    /** @type {HistoryRow | null} */
    let sessionToDelete = $state(null);

    let isMounted = true;
    let loadError = $state(false);
    let loadId = 0;
    onDestroy(() => { isMounted = false; });
    onMount(() => { void loadSessions(); });

    async function loadSessions() {
        const run = ++loadId;
        loading = true;
        loadError = false;
        try {
            const rows = await getSessions();
            if (isMounted && run === loadId) sessions = rows;
        } catch {
            if (isMounted && run === loadId) loadError = true;
        } finally {
            if (isMounted && run === loadId) loading = false;
        }
    }

    function filteredSessions() {
        let result = sessions;
        if (filter === 'today') {
            const today = new Date().toISOString().slice(0, 10);
            result = result.filter(s => (s.created_at || '').startsWith(today));
        } else if (filter === 'errors') {
            result = result.filter(s => (s.tool_errors || 0) > 0);
        } else if (filter === 'active') {
            result = result.filter(s => s.status === 'active');
        }
        if (skillFilter) {
            result = result.filter(s => s.skill_id === skillFilter);
        }
        if (search.trim()) {
            const q = search.toLowerCase();
            result = result.filter(s => (s.title || '').toLowerCase().includes(q));
        }
        return result;
    }

    /** @param {string} iso */
    function formatDate(iso) {
        if (!iso) return '-';
        const now = new Date();
        const today = now.toISOString().slice(0, 10);
        const dateStr = iso.slice(0, 10);
        const time = iso.slice(11, 16);
        if (dateStr === today) return `${$_('agent.history.today')} ${time}`;
        const yesterday = new Date(now.getTime() - 86400000).toISOString().slice(0, 10);
        if (dateStr === yesterday) return `${$_('agent.history.yesterday')} ${time}`;
        return `${dateStr} ${time}`;
    }

    /** @param {string | undefined} skillId */
    function skillIcon(skillId) {
        /** @type {Record<string, string>} */
        const icons = {
            'about-lamb': '🤖',
            'create-assistant': '➕',
            'improve-assistant': '✨',
            'explain-assistant': '🔍',
            'test-and-evaluate': '🧪',
            'test-lti-tools': '🔗',
        };
        return (skillId && icons[skillId]) || '💬';
    }

    /** @param {HistoryRow} s */
    async function resumeSession(s) {
        openTab(s.id, s.title || $_('agent.history.session'), s.assistant_id, s.skill_id);
        await goto(`/agent?session=${s.id}`);
    }

    /** @param {HistoryRow} s */
    function removeSession(s) {
        deleteFailed = false;
        sessionToDelete = s;
        showDeleteModal = true;
    }

    async function confirmDeleteSession() {
        if (!sessionToDelete) return;
        showDeleteModal = false;
        const s = sessionToDelete;
        sessionToDelete = null;
        try {
            await deleteSession(s.id);
            if (isMounted) await loadSessions();
        } catch {
            if (isMounted) deleteFailed = true;
        }
    }

    // Compute unique skills for filter dropdown
    function uniqueSkills() {
        const skills = new Set();
        for (const s of sessions) {
            if (s.skill_id) skills.add(s.skill_id);
        }
        return [...skills].sort();
    }
</script>

<div class="max-w-6xl mx-auto px-4 py-6">
    <div class="flex items-center justify-between mb-6">
        <h1 class="text-3xl font-bold text-brand">
            {$_('agent.history.title', { default: 'LAMB LEGATUS sessions' })}
        </h1>
        <a href="/agent" class="text-sm text-blue-600 hover:text-blue-800">
            &larr; {$_('agent.history.backToAgent', { default: 'Back to LAMB LEGATUS' })}
        </a>
    </div>

    <!-- Filters -->
    <div class="flex flex-wrap gap-3 mb-4">
        <div class="flex rounded-md border border-gray-300 text-sm overflow-hidden">
            {#each [
                ['all', $_('agent.history.all')], ['today', $_('agent.history.today')],
                ['active', $_('agent.history.active')], ['errors', $_('agent.history.errors')]
            ] as [val, label]}
                <button
                    aria-pressed={filter === val}
                    onclick={() => filter = val}
                    class="px-3 py-1.5 {filter === val ? 'bg-brand text-white' : 'bg-white text-gray-700 hover:bg-gray-50'}"
                >{label}</button>
            {/each}
        </div>
        <select
            bind:value={skillFilter}
            aria-label={$_('agent.history.skill')}
            class="text-sm border border-gray-300 rounded-md px-2 py-1.5"
        >
            <option value="">{$_('agent.history.allSkills')}</option>
            {#each uniqueSkills() as sk}
                <option value={sk}>{sk}</option>
            {/each}
        </select>
        <input
            type="text"
            bind:value={search}
            aria-label={$_('agent.history.search')}
            placeholder={$_('agent.history.search')}
            class="text-sm border border-gray-300 rounded-md px-3 py-1.5 w-48"
        >
    </div>

    {#if deleteFailed}
        <p role="alert" class="py-2 text-red-700">{$_('agent.history.deleteError')}</p>
    {/if}

    <!-- Sessions table -->
    {#if loading}
        <div class="text-center py-12 text-gray-400">{$_('agent.history.loading')}</div>
    {:else if loadError}
        <div role="alert" class="py-6">
            {$_('aacSettings.historyLoadError')}
            <button type="button" class="ml-3 text-blue-700 underline" onclick={loadSessions}>
                {$_('aacSettings.retryHistory')}
            </button>
        </div>
    {:else}
        {@const filtered = filteredSessions()}
        <div class="text-sm text-gray-500 mb-2">{$_('agent.history.count', { values: { count: filtered.length } })}</div>
        <div class="bg-white shadow rounded-lg border border-gray-200 overflow-hidden">
            <table class="w-full text-sm">
                <thead>
                    <tr class="border-b text-left text-xs text-gray-500 uppercase tracking-wider bg-gray-50">
                        <th class="px-4 py-3"></th>
                        <th class="px-4 py-3">{$_('agent.history.sessionTitle')}</th>
                        <th class="px-4 py-3">{$_('agent.history.skill')}</th>
                        <th class="px-4 py-3 text-center">{$_('agent.history.turns')}</th>
                        <th class="px-4 py-3 text-center">{$_('agent.history.tools')}</th>
                        <th class="px-4 py-3 text-center">{$_('agent.history.errors')}</th>
                        <th class="px-4 py-3">{$_('agent.history.updated')}</th>
                        <th class="px-4 py-3">{$_('agent.history.actions')}</th>
                    </tr>
                </thead>
                <tbody>
                    {#each filtered as s}
                        <tr class="border-b border-gray-100 hover:bg-gray-50">
                            <td class="px-4 py-3 text-lg">{skillIcon(s.skill_id)}</td>
                            <td class="px-4 py-3 font-medium text-gray-900">
                                <a href="/agent/history/{s.id}" class="hover:text-brand hover:underline">
                                    {s.title || s.id.slice(0, 8)}
                                </a>
                            </td>
                            <td class="px-4 py-3 text-gray-600">{s.skill_id || '-'}</td>
                            <td class="px-4 py-3 text-center text-gray-600">{s.turn_count || 0}</td>
                            <td class="px-4 py-3 text-center text-gray-600">{s.tool_calls || 0}</td>
                            <td class="px-4 py-3 text-center {(s.tool_errors || 0) > 0 ? 'text-red-600 font-semibold' : 'text-gray-400'}">{s.tool_errors || 0}</td>
                            <td class="px-4 py-3 text-gray-500 text-xs">{formatDate(s.updated_at)}</td>
                            <td class="px-4 py-3">
                                <div class="flex gap-2">
                                    {#if s.status === 'active'}
                                        <button onclick={() => resumeSession(s)} class="text-xs text-blue-600 hover:text-blue-800 font-medium">{$_('agent.history.resume')}</button>
                                    {/if}
                                    <a href="/agent/history/{s.id}" class="text-xs text-gray-600 hover:text-gray-800">{$_('agent.history.review')}</a>
                                    <button onclick={() => removeSession(s)} class="text-xs text-red-500 hover:text-red-700">{$_('common.delete')}</button>
                                </div>
                            </td>
                        </tr>
                    {/each}
                    {#if filtered.length === 0}
                        <tr><td colspan="8" class="px-4 py-8 text-center text-gray-400 italic">{$_('agent.history.noMatches')}</td></tr>
                    {/if}
                </tbody>
            </table>
        </div>
    {/if}
</div>

<!-- Delete Session Confirmation Modal -->
<ConfirmationModal
    bind:isOpen={showDeleteModal}
    title={$_('agent.history.deleteSessionTitle', { default: 'Delete Session' })}
    message={sessionToDelete ? $_('agent.history.confirmDeleteSession', {
        values: { name: sessionToDelete.title || sessionToDelete.id?.slice(0, 8) || '' },
        default: 'Delete the session “{name}”?'
    }) : ''}
    confirmText={$_('common.delete', { default: 'Delete' })}
    variant="danger"
    onconfirm={confirmDeleteSession}
    oncancel={() => { showDeleteModal = false; sessionToDelete = null; }}
/>
