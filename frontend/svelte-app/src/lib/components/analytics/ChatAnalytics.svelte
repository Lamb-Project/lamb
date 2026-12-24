<script>
    /**
     * ChatAnalytics Component
     * Displays chat analytics and conversation history for a learning assistant
     * 
     * Features:
     * - Usage statistics cards
     * - Date range filtering
     * - Paginated chat list
     * - Inline expandable chat details (no modal)
     * 
     * Created: December 27, 2025
     * Updated: December 28, 2025 - Replaced modal with inline expandable rows
     */
    
    import { untrack } from 'svelte';
    import { _ } from '$lib/i18n';
    import { renderMarkdownWithMath } from '$lib/utils/renderMarkdown.js';
    import Pagination from '$lib/components/common/Pagination.svelte';
    import { 
        getAssistantChats,
        exportAssistantChats,
        getAssistantStats, 
        getAssistantTimeline,
        getChatDetail,
        formatDate,
        formatShortDate 
    } from '$lib/services/analyticsService';
    
    // Props
    let { assistant = null, aggregateOnly = false } = $props();
    
    /**
     * @typedef {import('$lib/services/analyticsService').ChatSummary} ChatSummary
     * @typedef {import('$lib/services/analyticsService').ChatMessage} ChatMessage
     * @typedef {import('$lib/services/analyticsService').TimelineDataPoint} TimelineDataPoint
     * @typedef {import('$lib/services/analyticsService').AnalyticsStats} AnalyticsStats
     */

    // State
    let loading = $state(true);
    let error = $state('');
    /** @type {AnalyticsStats | null} */
    let stats = $state(null);
    /** @type {ChatSummary[]} */
    let chats = $state([]);
    let exporting = $state(false);
    let exportError = $state(false);
    let appliedFilters = $state({});
    /** @type {TimelineDataPoint[]} */
    let timeline = $state([]);
    
    // Pagination state
    let currentPage = $state(1);
    let totalPages = $state(1);
    let totalItems = $state(0);
    let itemsPerPage = $state(20);
    
    // Filter state
    let startDate = $state('');
    let endDate = $state('');
    let selectedSource = $state('');
    let searchContent = $state('');
    let showFilters = $state(false);
    const origins = ['activity', 'lamb_internal', 'api'];
    let requestId = 0;
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let pendingFilter = $state();
    /** @param {ChatSummary} chat */
    const chatKey = chat => chat.source + ':' + chat.id;
    /** @param {string} source */
    const originLabel = source => $_('sharedActivity.' + (origins.includes(source) ? source : 'unknown'));
    
    // Expanded chats state (replaces modal)
    // Map of source:chat.id -> { loading: boolean, messages: [], error: string|null }
    /** @type {Record<string, {loading: boolean, messages: ChatMessage[], error: string | null}>} */
    let expandedChats = $state({});
    const chatRows = $derived(chats.map(chat => ({ chat, chatDetail: expandedChats[chatKey(chat)] })));
    
    // Derived values
    let assistantId = $derived(assistant?.id);
    let assistantName = $derived(assistant?.name?.replace(/^\d+_/, '') || 'Assistant');
    let hasActiveFilters = $derived(startDate || endDate || selectedSource || searchContent);
    // Only show timeline if we have at least 3 days with activity - otherwise it's not meaningful
    let hasTimelineData = $derived(
        timeline.length >= 3 && timeline.filter(t => t.chat_count > 0).length >= 2
    );
    
    // Load data on mount and when assistant changes
    $effect(() => {
        if (assistantId) {
            untrack(() => loadData());
        }
        return () => {
            requestId += 1;
            clearTimeout(pendingFilter);
        };
    });
    
    async function downloadChats() {
        exporting = true;
        exportError = false;
        try {
            await exportAssistantChats(assistantId, appliedFilters);
        } catch {
            exportError = true;
        } finally {
            exporting = false;
        }
    }

    // Retain live filtering, but do not reload on every keystroke or
    // export the previous selection while the new query is waiting.
    function scheduleFilter() {
        clearTimeout(pendingFilter);
        pendingFilter = setTimeout(handleFilter, 250);
    }

    async function loadData() {
        clearTimeout(pendingFilter);
        pendingFilter = undefined;
        const revision = ++requestId;
        loading = true;
        error = '';
        exportError = false;
        expandedChats = {};
        chats = [];
        totalItems = 0;
        const period = { startDate, endDate, source: selectedSource };
        const filters = { ...period, searchContent };
        try {
            const [usage, history, series] = await Promise.all([
                getAssistantStats(assistantId, period),
                aggregateOnly ? null : getAssistantChats(assistantId, {
                    page: currentPage, perPage: itemsPerPage, ...filters
                }),
                getAssistantTimeline(assistantId, { ...period, period: 'day' }).catch(() => null)
            ]);
            if (revision !== requestId) return;
            appliedFilters = filters;
            stats = usage.stats;
            timeline = series?.data?.slice(-14) || [];
            chats = history?.chats || [];
            totalItems = history?.total || 0;
            totalPages = history?.total_pages || 1;
        } catch (e) {
            if (revision !== requestId) return;
            stats = null;
            timeline = [];
            error = e instanceof Error ? e.message : 'Failed to load analytics';
        } finally {
            if (revision === requestId) loading = false;
        }
    }

    async function handleFilter() {
        currentPage = 1;
        await loadData();
    }
    
    async function handleClearFilter() {
        startDate = '';
        endDate = '';
        selectedSource = '';
        searchContent = '';
        showFilters = false;
        currentPage = 1;
        await loadData();
    }
    
    /** @param {CustomEvent<{page: number}>} event */
    function handlePageChange(event) {
        currentPage = event.detail.page;
        loadData();
    }
    
    /** @param {CustomEvent<{itemsPerPage: number}>} event */
    function handleItemsPerPageChange(event) {
        itemsPerPage = event.detail.itemsPerPage;
        currentPage = 1;
        loadData();
    }
    
    /**
     * Toggle chat expansion - loads detail on first open
     * @param {ChatSummary} chat
     */
    async function toggleChatExpansion(chat) {
        const key = chatKey(chat);
        if (expandedChats[key]) {
            delete expandedChats[key];
            return;
        }
        expandedChats[key] = { loading: true, messages: [], error: null };
        const pending = expandedChats[key];
        try {
            const detail = await getChatDetail(assistantId, chat.id, chat.source);
            if (expandedChats[key] !== pending) return;
            expandedChats[key] = { loading: false, messages: detail.messages || [], error: null };
        } catch {
            if (expandedChats[key] !== pending) return;
            expandedChats[key] = { loading: false, messages: [], error: 'Failed to load messages' };
        }
    }

    /**
     * Render one transcript message as HTML.
     * @param {string} content
     * The renderer returns escaped text for a message it cannot render. This guard is for a
     * failure outside it: one message must never take the whole transcript down.
     */
    function renderMessage(content) {
        try {
            return renderMarkdownWithMath(content);
        } catch {
            let text = '';
            try { text = typeof content === 'string' ? content : JSON.stringify(content) ?? ''; } catch { /* Shown empty. */ }
            return '<pre style="white-space:pre-wrap">' + text.replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`) + '</pre>';
        }
    }
</script>

{#if !loading && !error && assistant?.id}
<span hidden data-aac-resource="assistant" data-aac-id={assistant.id} data-aac-tab="activity"></span>
{/if}

<div class="space-y-6">
    <!-- Header -->
    <div class="flex items-center justify-between">
        <div class="flex items-baseline gap-3">
            <h2 class="text-xl font-semibold text-gray-800">
                {$_('sharedActivity.title')}
            </h2>
            <p class="text-sm text-gray-500">{assistantName}</p>
        </div>
        <button
            type="button"
            onclick={loadData}
            disabled={loading}
            class="px-3 py-1.5 text-sm bg-white border border-gray-300 rounded-md hover:bg-gray-50 disabled:opacity-50"
        >
            {loading ? 'Loading...' : '🔄 Refresh'}
        </button>
    </div>
    
    {#if error}
        <div class="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-md">
            {error}
        </div>
    {/if}
    
    <div class="flex flex-wrap items-center justify-between gap-3">
        {#if !aggregateOnly}
            <p class="max-w-2xl text-sm text-gray-600">{$_('sharedActivity.privacy')}</p>
        {/if}
        <label class="flex items-center gap-2 text-sm font-medium text-gray-700">
            {$_('sharedActivity.origin')}
            <select id="origin-filter" class="rounded-md border-gray-300 bg-white text-sm"
                value={selectedSource}
                onchange={event => { selectedSource = event.currentTarget.value; handleFilter(); }}>
                <option value="">{$_('sharedActivity.all')}</option>
                {#each origins as source}
                    <option value={source}>{originLabel(source)}</option>
                {/each}
            </select>
        </label>
    </div>

    {#if loading && !stats}
        <div class="flex items-center justify-center py-12">
            <div class="text-gray-500">Loading analytics...</div>
        </div>
    {:else}
        <!-- Stats Summary (Compact) -->
        {#if stats}
            <div class="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
                <div class="flex items-center gap-1.5">
                    <span class="text-gray-400">💬</span>
                    <span class="font-semibold text-gray-900">{stats.total_chats}</span>
                    <span class="text-gray-500">{$_('analytics.stats.chats', { values: { n: stats.total_chats } })}</span>
                </div>
                {#if stats.unique_users > 0}
                <div class="flex items-center gap-1.5">
                    <span class="text-gray-400">👥</span>
                    <span class="font-semibold text-gray-900">{stats.unique_users}</span>
                    <span class="text-gray-500">{$_('analytics.stats.users', { values: { n: stats.unique_users } })}</span>
                </div>
                {/if}
                <div class="flex items-center gap-1.5">
                    <span class="text-gray-400">✉️</span>
                    <span class="font-semibold text-gray-900">{stats.total_messages}</span>
                    <span class="text-gray-500">{$_('analytics.stats.messages', { values: { n: stats.total_messages } })}</span>
                </div>
                <div class="flex items-center gap-1.5 text-gray-500">
                    <span class="text-gray-400">⌀</span>
                    <span class="font-medium text-gray-700">{stats.avg_messages_per_chat}</span>
                    <span>{$_('analytics.stats.messagesPerChat')}</span>
                </div>
            </div>
        {/if}
        
        {#if stats?.api_calls}
            <p class="text-sm text-gray-700" data-testid="api-usage">
                {$_('sharedActivity.calls', { values: { calls: stats.api_calls, unsaved: stats.api_calls_without_history } })}
            </p>
        {/if}

        <!-- Activity Timeline -->
        {#if hasTimelineData}
            <div class="bg-white border border-gray-200 rounded-lg p-4 shadow-sm">
                <h3 class="text-sm font-medium text-gray-700 mb-3">Recent Activity (Last 14 Days)</h3>
                <div class="flex items-end justify-between gap-1 h-24">
                    {#each timeline as point}
                        {@const maxChats = Math.max(...timeline.map(t => t.chat_count)) || 1}
                        {@const height = (point.chat_count / maxChats) * 100}
                        <div class="flex flex-col items-center flex-1 group">
                            <div 
                                class="w-full bg-indigo-500 hover:bg-indigo-600 rounded-t transition-all duration-300 cursor-default"
                                style="height: {point.chat_count > 0 ? Math.max(height, 8) : 2}%"
                                title="{point.date}: {point.chat_count} chat{point.chat_count !== 1 ? 's' : ''}, {point.message_count} message{point.message_count !== 1 ? 's' : ''}"
                            ></div>
                            <div class="text-xs text-gray-400 mt-1 whitespace-nowrap">
                                {point.date.slice(-5)}
                            </div>
                        </div>
                    {/each}
                </div>
            </div>
        {/if}
        
        {#if !aggregateOnly && !error}
        <!-- Filter Section - Collapsible -->
        <div class="bg-white border border-gray-200 rounded-lg shadow-sm overflow-hidden">
            <!-- Filter Toggle Header -->
            <button
                type="button"
                onclick={() => showFilters = !showFilters}
                class="w-full px-4 py-3 flex items-center justify-between hover:bg-gray-50 transition-colors"
            >
                <div class="flex items-center gap-2">
                    <svg 
                        class="w-4 h-4 text-gray-500 transition-transform {showFilters ? 'rotate-90' : ''}" 
                        fill="none" 
                        stroke="currentColor" 
                        viewBox="0 0 24 24"
                    >
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 5l7 7-7 7" />
                    </svg>
                    <span class="text-sm font-medium text-gray-700">
                        {#if hasActiveFilters}
                            Filters Active
                        {:else}
                            Filter Results
                        {/if}
                    </span>
                    {#if hasActiveFilters}
                        <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-indigo-100 text-indigo-800">
                            {(startDate ? 1 : 0) + (endDate ? 1 : 0) + (selectedSource ? 1 : 0) + (searchContent ? 1 : 0)} active
                        </span>
                    {/if}
                </div>
                <span class="text-xs text-gray-400">
                    {showFilters ? 'Click to collapse' : 'Click to expand'}
                </span>
            </button>
            
            <!-- Filter Controls (Collapsible) -->
            {#if showFilters}
                <div class="px-4 pb-4 pt-2 border-t border-gray-100 bg-gray-50">
                    <!-- Content Search - Full Width on Top -->
                    <div class="w-full mb-4">
                        <label for="content-search" class="block text-xs font-medium text-gray-600 mb-1">
                            Search Content
                        </label>
                        <div class="flex gap-2">
                            <input
                                type="text"
                                id="content-search"
                                bind:value={searchContent}
                                oninput={scheduleFilter}
                                placeholder="Search in chat messages..."
                                class="flex-1 px-3 py-1.5 border border-gray-300 rounded-md text-sm focus:ring-indigo-500 focus:border-indigo-500 bg-white"
                            />
                            <div class="flex gap-1">
                                <button
                                    type="button"
                                    onclick={() => { searchContent += '%'; scheduleFilter(); }}
                                    title="Insert wildcard (%) - matches any characters"
                                    class="px-2 py-1.5 text-xs bg-gray-100 hover:bg-gray-200 border border-gray-300 rounded text-gray-700"
                                >
                                    %
                                </button>
                                <button
                                    type="button"
                                    onclick={() => { searchContent += '_'; scheduleFilter(); }}
                                    title="Insert single char wildcard (_) - matches one character"
                                    class="px-2 py-1.5 text-xs bg-gray-100 hover:bg-gray-200 border border-gray-300 rounded text-gray-700"
                                >
                                _
                                </button>
                            </div>
                        </div>
                        <p class="text-xs text-gray-500 mt-1">
                            Use % for any characters, _ for single character
                        </p>
                    </div>

                    <!-- Other Filters -->
                    <div class="flex flex-wrap items-end gap-4">
                        <!-- Date Range -->
                        <div class="flex gap-2 items-end">
                            <div>
                                <label for="start-date" class="block text-xs font-medium text-gray-600 mb-1">
                                    From
                                </label>
                                <input
                                    type="date"
                                    id="start-date"
                                    bind:value={startDate} onchange={scheduleFilter}
                                    class="px-3 py-1.5 border border-gray-300 rounded-md text-sm focus:ring-indigo-500 focus:border-indigo-500 bg-white"
                                />
                            </div>
                            <span class="text-gray-400 pb-2">–</span>
                            <div>
                                <label for="end-date" class="block text-xs font-medium text-gray-600 mb-1">
                                    To
                                </label>
                                <input
                                    type="date"
                                    id="end-date"
                                    bind:value={endDate} onchange={scheduleFilter}
                                    class="px-3 py-1.5 border border-gray-300 rounded-md text-sm focus:ring-indigo-500 focus:border-indigo-500 bg-white"
                                />
                            </div>
                        </div>

                        <!-- Action Buttons -->
                        <div class="flex gap-2">
                            <button
                                type="button"
                                onclick={handleFilter}
                                class="px-4 py-1.5 bg-indigo-600 text-white rounded-md text-sm hover:bg-indigo-700 focus:ring-2 focus:ring-indigo-500 transition-colors"
                            >
                                Apply
                            </button>
                            {#if hasActiveFilters}
                                <button
                                    type="button"
                                    onclick={handleClearFilter}
                                    class="px-4 py-1.5 bg-white border border-gray-300 text-gray-700 rounded-md text-sm hover:bg-gray-50 transition-colors"
                                >
                                    Clear all
                                </button>
                            {/if}
                        </div>
                    </div>
                </div>
            {/if}
        </div>
        
        <!-- Chats Table -->
        <div class="bg-white border border-gray-200 rounded-lg shadow-sm overflow-hidden">
            <div class="flex items-center justify-between gap-3 px-4 py-3 border-b border-gray-200">
                <h3 class="text-sm font-medium text-gray-700">Chat History</h3>
                <button type="button" onclick={downloadChats} disabled={loading || !!pendingFilter || exporting || !totalItems}
                    class="px-3 py-1.5 text-sm bg-white border border-gray-300 rounded-md text-gray-700 hover:bg-gray-50 disabled:opacity-50">
                    {exporting ? $_('analytics.exporting') : $_('analytics.exportCsv')}
                </button>
            </div>
            {#if exportError}
                <p class="px-4 py-2 text-sm text-red-700" role="alert">{$_('analytics.exportFailed')}</p>
            {/if}
            
            {#if chats.length === 0}
                <div class="px-4 py-8 text-center text-gray-500">
                    No chat conversations found for this assistant.
                </div>
            {:else}
                <div class="overflow-x-auto">
                    <table class="min-w-full divide-y divide-gray-200">
                        <thead class="bg-gray-50">
                            <tr>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider w-10">
                                    <!-- Eye toggle column -->
                                </th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                    Date
                                </th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                    {$_('sharedActivity.origin')}
                                </th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                    Title
                                </th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                    Messages
                                </th>
                            </tr>
                        </thead>
                        <tbody class="bg-white divide-y divide-gray-200">
                            {#each chatRows as { chat, chatDetail } (chatKey(chat))}
                                <!-- Main row -->
                                <tr 
                                    class="hover:bg-gray-50 cursor-pointer transition-colors {chatDetail ? 'bg-indigo-50' : ''}"
                                    onclick={() => toggleChatExpansion(chat)}
                                >
                                    <td class="px-4 py-3 whitespace-nowrap text-center">
                                        <button
                                            type="button"
                                            class="text-xl transition-all duration-200 hover:scale-110 {chatDetail ? 'text-indigo-600' : 'text-gray-400 hover:text-gray-600'}"
                                            title={chatDetail ? 'Hide conversation' : 'Show conversation'}
                                            aria-label={chatDetail ? 'Hide conversation' : 'Show conversation'}
                                        >
                                            {#if chatDetail}
                                                <!-- Open eye - conversation visible -->
                                                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                                                </svg>
                                            {:else}
                                                <!-- Closed eye - conversation hidden -->
                                                <svg class="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21" />
                                                </svg>
                                            {/if}
                                        </button>
                                    </td>
                                    <td class="px-4 py-3 whitespace-nowrap text-sm text-gray-500">
                                        {formatShortDate(chat.created_at)}
                                    </td>
                                    <td class="px-4 py-3 whitespace-nowrap text-sm text-gray-900">
                                        {originLabel(chat.source)}
                                    </td>
                                    <td class="px-4 py-3 text-sm text-gray-900 max-w-xs truncate">
                                        {chat.title || 'Untitled Chat'}
                                    </td>
                                    <td class="px-4 py-3 whitespace-nowrap text-sm text-gray-500">
                                        {chat.message_count}
                                    </td>
                                </tr>
                                
                                <!-- Expandable content row -->
                                {#if chatDetail}
                                    <tr class="bg-slate-50">
                                        <td colspan="5" class="p-0">
                                            <div class="border-l-4 border-indigo-400 mx-4 my-3">
                                                <!-- Chat header in expanded view -->
                                                <div class="px-4 py-2 bg-gradient-to-r from-slate-100 to-transparent border-b border-slate-200">
                                                    <div class="flex items-center justify-between">
                                                        <div class="flex items-center gap-3">
                                                            <span class="text-lg">💬</span>
                                                            <div>
                                                                <span class="font-medium text-gray-800">{chat.title || 'Chat Conversation'}</span>
                                                                <span class="text-sm text-gray-500 ml-2">
                                                                    {originLabel(chat.source)} • {formatDate(chat.created_at)}
                                                                </span>
                                                            </div>
                                                        </div>
                                                        <button
                                                            type="button"
                                                            onclick={(e) => { e.stopPropagation(); toggleChatExpansion(chat); }}
                                                            class="text-gray-400 hover:text-gray-600 p-1 rounded hover:bg-slate-200 transition-colors"
                                                            title="Hide conversation"
                                                        >
                                                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 15l7-7 7 7" />
                                                            </svg>
                                                        </button>
                                                    </div>
                                                </div>
                                                
                                                <!-- Messages scrollable container -->
                                                <div class="max-h-80 overflow-y-auto px-4 py-3 space-y-3 bg-white">
                                                    {#if chatDetail?.loading}
                                                        <div class="flex items-center justify-center py-6">
                                                            <div class="flex items-center gap-2 text-gray-500">
                                                                <svg class="animate-spin h-4 w-4" fill="none" viewBox="0 0 24 24">
                                                                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                                                                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                                                                </svg>
                                                                <span>Loading conversation...</span>
                                                            </div>
                                                        </div>
                                                    {:else if chatDetail?.error}
                                                        <div class="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-md text-sm">
                                                            {chatDetail.error}
                                                        </div>
                                                    {:else if chatDetail?.messages && chatDetail.messages.length > 0}
                                                        {#each chatDetail.messages as message}
                                                            <div class="flex {message.role === 'user' ? 'justify-end' : 'justify-start'}">
                                                                <div class="max-w-[85%] {message.role === 'user' 
                                                                    ? 'bg-indigo-600 text-white rounded-2xl rounded-br-md' 
                                                                    : 'bg-gray-100 text-gray-900 rounded-2xl rounded-bl-md'} px-4 py-2.5 shadow-sm">
                                                                    <div class="text-xs {message.role === 'user' ? 'text-indigo-200' : 'text-gray-500'} mb-1 flex items-center gap-1">
                                                                        {#if message.role === 'user'}
                                                                            <svg class="w-3 h-3" fill="currentColor" viewBox="0 0 20 20">
                                                                                <path fill-rule="evenodd" d="M10 9a3 3 0 100-6 3 3 0 000 6zm-7 9a7 7 0 1114 0H3z" clip-rule="evenodd" />
                                                                            </svg>
                                                                            <span>User</span>
                                                                        {:else}
                                                                            <svg class="w-3 h-3" fill="currentColor" viewBox="0 0 20 20">
                                                                                <path d="M2 10a8 8 0 018-8v8h8a8 8 0 11-16 0z" />
                                                                                <path d="M12 2.252A8.014 8.014 0 0117.748 8H12V2.252z" />
                                                                            </svg>
                                                                            <span>Assistant</span>
                                                                        {/if}
                                                                        {#if message.timestamp}
                                                                            <span class="ml-1 opacity-75">• {formatDate(message.timestamp)}</span>
                                                                        {/if}
                                                                    </div>
                                                                    <div class="text-sm whitespace-pre-wrap break-words leading-relaxed">
                                                                        {@html renderMessage(message.content)}
                                                                    </div>
                                                                    {#if message.interrupted}
                                                                        <p class="mt-1 text-xs font-semibold text-amber-800">{$_('analytics.incompleteReply')}</p>
                                                                    {/if}
                                                                    {#if message.attachment_count}
                                                                        <p class="mt-1 text-xs text-gray-600">{$_('analytics.attachedFiles')} ({message.attachment_count}) {message.attachment_types?.join(', ') || ''}</p>
                                                                    {/if}
                                                                </div>
                                                            </div>
                                                        {/each}
                                                    {:else}
                                                        <div class="text-center text-gray-500 py-6 text-sm">
                                                            No messages in this conversation.
                                                        </div>
                                                    {/if}
                                                </div>
                                            </div>
                                        </td>
                                    </tr>
                                {/if}
                            {/each}
                        </tbody>
                    </table>
                </div>
                
                <!-- Pagination -->
                <Pagination
                    {currentPage}
                    {totalPages}
                    {totalItems}
                    {itemsPerPage}
                    on:pageChange={handlePageChange}
                    on:itemsPerPageChange={handleItemsPerPageChange}
                />
            {/if}
        </div>
        {/if}
    {/if}
</div>




