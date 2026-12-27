<script lang="ts">
    import { untrack } from 'svelte';
    import { _, locale } from '$lib/i18n.js';
    import { page } from '$app/stores';
    import CreatorAccess from '$lib/CreatorAccess.svelte';
    import { dashboardUrl, pageSize, read, shownName } from './dashboard';
    import type { Activity, Stats, Students, Chats, Transcript } from './dashboard';

    let token = $state('');
    let resource = $state('');
    let loading = $state(true);
    let failed = $state(false);
    let activityInfo = $state<Activity | null>(null);
    let stats = $state<Stats | null>(null);
    let students = $state<Students | null>(null);
    let chatsInfo = $state<Chats | null>(null);
    let studentPage = $state(1);
    let chatPage = $state(1);
    let studentError = $state(false);
    let chatError = $state(false);
    let chatFilterAsst = $state('');
    const assistantNames = $derived((stats?.assistants || []).map((assistant) => assistant.name));
    const exportUrl = $derived(dashboardUrl('chats/export', token, resource, chatFilterAsst));
    const enterUrl = $derived('/lamb/v1/lti/enter-chat?' + new URLSearchParams({ resource_link_id: resource, token }));
    let expandedChats = $state<Record<string, boolean>>({});
    let chatTranscripts = $state<Record<string, Transcript | undefined>>({});
    let transcriptErrors = $state<Record<string, boolean>>({});
    let summaryRead: AbortController | undefined;
    let studentRead: AbortController | undefined;
    let chatRead: AbortController | undefined;
    const transcripts = new Map<string, AbortController>();

    function clearDetails() {
        for (const controller of transcripts.values()) controller.abort();
        transcripts.clear();
        expandedChats = {};
        transcriptErrors = {};
        chatTranscripts = {};
    }

    function cancel() {
        summaryRead?.abort();
        studentRead?.abort();
        chatRead?.abort();
        clearDetails();
    }

    $effect(() => {
        const url = $page.url;
        untrack(() => {
            token = url.searchParams.get('token') ?? '';
            resource = url.searchParams.get('resource_link_id') ?? '';
            void loadSummary();
        });
        return cancel;
    });

    async function loadSummary() {
        cancel();
        failed = false;
        activityInfo = stats = null;
        students = chatsInfo = null;
        chatFilterAsst = '';
        loading = !!token;
        if (!token) return;
        summaryRead = new AbortController();
        const { signal } = summaryRead;
        try {
            const [info, totals] = await Promise.all([
                read('info', dashboardUrl('info', token, resource), signal),
                read('stats', dashboardUrl('stats', token, resource), signal)
            ]);
            if (signal.aborted) return;
            activityInfo = info;
            stats = totals;
            if (info.identify_chat_originator) void loadStudents(1);
            if (info.chat_visibility_enabled) void loadChats(1);
        } catch {
            if (!signal.aborted) failed = true;
        } finally {
            if (!signal.aborted) loading = false;
        }
    }

    async function loadStudents(number: number) {
        if (!activityInfo?.identify_chat_originator) return;
        studentRead?.abort();
        studentRead = new AbortController();
        const { signal } = studentRead;
        studentPage = number;
        studentError = false;
        students = null;
        try {
            const result = await read('students', dashboardUrl('students', token, resource, '', number), signal);
            if (signal.aborted) return;
            const last = Math.max(1, Math.ceil(result.total / pageSize));
            if (number > last) void loadStudents(last);
            else students = result;
        } catch {
            if (!signal.aborted) studentError = true;
        }
    }

    async function loadChats(number: number, assistant = chatFilterAsst) {
        if (!activityInfo?.chat_visibility_enabled) return;
        chatRead?.abort();
        clearDetails();
        chatRead = new AbortController();
        const { signal } = chatRead;
        chatFilterAsst = assistant;
        chatPage = number;
        chatError = false;
        chatsInfo = null;
        try {
            const result = await read('chats', dashboardUrl('chats', token, resource, assistant, number), signal);
            if (signal.aborted) return;
            const last = Math.max(1, Math.ceil(result.total / pageSize));
            if (number > last) void loadChats(last, assistant);
            else chatsInfo = result;
        } catch {
            if (!signal.aborted) chatError = true;
        }
    }

    function formatTime(ts?: string | number | null) {
        if (!ts) return $_('courseDashboard.never');
        const date = new Date(typeof ts === 'number' ? ts * 1000 : ts);
        return Number.isNaN(date.getTime()) ? String(ts) : date.toLocaleString($locale || 'en');
    }

    function toggleChat(id: string) {
        expandedChats[id] = !expandedChats[id];
        if (expandedChats[id] && !chatTranscripts[id]) void loadTranscript(id);
    }

    async function loadTranscript(id: string) {
        if (!activityInfo?.chat_visibility_enabled || transcripts.has(id)) return;
        const controller = new AbortController();
        transcripts.set(id, controller);
        transcriptErrors[id] = false;
        try {
            const url = dashboardUrl('chats/' + encodeURIComponent(id), token, resource);
            const result = await read('transcript', url, controller.signal);
            if (!controller.signal.aborted) chatTranscripts[id] = result;
        } catch {
            if (!controller.signal.aborted) transcriptErrors[id] = true;
        } finally {
            if (transcripts.get(id) === controller) transcripts.delete(id);
        }
    }
</script>

{#snippet retry(message: string, handler: () => void)}
    <div role="alert" class="flex flex-wrap items-center justify-between gap-3 p-3 text-red-800 bg-red-50 rounded-lg">
        <span>{message}</span>
        <button type="button" class="underline font-medium" onclick={handler}>{$_('courseDashboard.retry')}</button>
    </div>
{/snippet}

{#snippet pager(title: string, current: number, total: number, load: (n: number) => void)}
    {#if total > pageSize}
        <nav aria-label={title} class="mt-4 flex flex-wrap gap-3 items-center justify-center text-sm">
            <button type="button" class="border rounded-lg px-3 py-2 disabled:opacity-50"
                disabled={current === 1} onclick={() => load(current - 1)}>{$_('courseDashboard.previous')}</button>
            <span aria-live="polite">
                {$_('courseDashboard.range', { values: {
                    start: (current - 1) * pageSize + 1,
                    end: Math.min(total, current * pageSize), total
                } })}
            </span>
            <button type="button" class="border rounded-lg px-3 py-2 disabled:opacity-50"
                disabled={current * pageSize >= total} onclick={() => load(current + 1)}>{$_('courseDashboard.next')}</button>
        </nav>
    {/if}
{/snippet}


<div class="bg-gray-50 min-h-screen">
    <div class="max-w-5xl mx-auto px-4 py-6">
        {#if !$locale}
            <div aria-busy="true"></div>
        {:else if loading}
            <div class="flex justify-center p-12">
                <span class="text-gray-500 text-lg">{$_('courseDashboard.loading')}</span>
            </div>
        {:else if failed || !token}
            <div class="bg-red-50 text-red-600 p-6 rounded-xl shadow-sm border border-red-100">
                <strong class="block text-lg mb-2">{$_('courseDashboard.error')}</strong>
                {#if !token}
                    <p role="alert">{$_('courseDashboard.reopen')}</p>
                {:else}
                    {@render retry($_('courseDashboard.summaryError'), loadSummary)}
                {/if}
            </div>
        {:else if activityInfo && stats}
            <!-- Header -->
            <div class="bg-white rounded-xl shadow-sm border p-6 mb-6">
                <div class="flex flex-col md:flex-row md:items-start justify-between gap-4">
                    <div class="flex items-center gap-3">
                        <div class="w-10 h-10 bg-blue-100 rounded-lg flex items-center justify-center text-xl shrink-0">🐑</div>
                        <div>
                            <h1 class="text-xl font-bold text-gray-900">{activityInfo.activity_name || $_('courseDashboard.activity')}</h1>
                            <p class="text-sm text-gray-500">
                                {activityInfo.org_name || ''} / {activityInfo.lms_origin || $_('setupHub.steps.lmsMissing')} / {activityInfo.context_title || activityInfo.context_id || $_('setupHub.steps.courseMissing')}
                            </p>
                            <p class="text-xs text-gray-400 mt-0.5">
                                {$_('courseDashboard.owner')} · {activityInfo.owner_name}
                                {#if activityInfo.created_at} · {$_('courseDashboard.created')} {formatTime(activityInfo.created_at)}{/if}
                            </p>
                        </div>
                    </div>
                    <div class="flex flex-col gap-2 md:items-end">
                        <a href={enterUrl} referrerpolicy="no-referrer"
                           class="inline-flex items-center gap-2 bg-blue-600 text-white px-5 py-2.5 rounded-lg font-medium hover:bg-blue-700 transition-colors text-sm whitespace-nowrap">
                            <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" /></svg>
                            {$_('courseDashboard.open')}
                        </a>
                        <a href="/activities" class="text-sm text-blue-700">{$_('courseDashboard.activities')}</a>
                        {#if activityInfo.team_name}
                            <form action="/lamb/v1/lti/dashboard/team" method="post" target="_blank" rel="noopener">
                                <input type="hidden" name="ticket" value={token} />
                                <button class="text-sm text-blue-700" data-open-course-team>
                                    {$_('courseDashboard.openTeam')} · {activityInfo.team_name}
                                </button>
                            </form>
                        {/if}
                        <CreatorAccess {token} accounts={activityInfo.creator_access} />
                    </div>
                </div>
            </div>

            <!-- Stats Cards -->
            <div class="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
                <div class="bg-white rounded-xl shadow-sm border p-4 text-center">
                    <div class="text-2xl font-bold text-gray-900">{stats.total_students || 0}</div>
                    <div class="text-xs text-gray-500 mt-1">{$_('courseDashboard.students')}</div>
                </div>
                <div class="bg-white rounded-xl shadow-sm border p-4 text-center">
                    <div class="text-2xl font-bold text-gray-900">{stats.total_chats || 0}</div>
                    <div class="text-xs text-gray-500 mt-1">{$_('courseDashboard.chats')}</div>
                </div>
                <div class="bg-white rounded-xl shadow-sm border p-4 text-center">
                    <div class="text-2xl font-bold text-gray-900">{stats.total_messages || 0}</div>
                    <div class="text-xs text-gray-500 mt-1">{$_('courseDashboard.messages')}</div>
                </div>
                <div class="bg-white rounded-xl shadow-sm border p-4 text-center">
                    <div class="text-2xl font-bold text-gray-900">{stats.active_last_7d || 0}</div>
                    <div class="text-xs text-gray-500 mt-1">{$_('courseDashboard.week')}</div>
                </div>
            </div>

            <!-- Assistants -->
            <div class="bg-white rounded-xl shadow-sm border p-6 mb-6">
                <div class="flex items-center justify-between mb-4">
                    <h2 class="text-lg font-semibold text-gray-900">{$_('courseDashboard.assistants')}</h2>
                    {#if activityInfo.can_manage}
                        <!-- We link to the specific setup URL -->
                        <a href={'/m/chat/setup?' + new URLSearchParams({ token, reconfigure: 'true' })} referrerpolicy="no-referrer"
                           class="text-sm text-blue-600 hover:text-blue-800 font-medium flex items-center gap-1">
                            <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z" /></svg>
                            {$_('courseDashboard.manage')}
                        </a>
                    {/if}
                </div>
                <div class="space-y-2">
                    {#each (stats.assistants || []) as asst}
                        <div class="flex items-center justify-between p-3 bg-gray-50 rounded-lg">
                            <div class="flex flex-wrap items-center gap-2">
                                <span class="w-2 h-2 rounded-full bg-green-500 shrink-0"></span>
                                <span class="font-medium text-gray-900 text-sm whitespace-nowrap">{shownName(asst.name, assistantNames)}</span>
                                <span class="text-xs text-gray-400 whitespace-nowrap">{#if asst.owner_name || asst.owner}{$_('courseDashboard.author', { values: { owner: asst.owner_name || asst.owner || '' } })}{/if}</span>
                            </div>
                            <div class="text-xs text-gray-500 text-right shrink-0 ml-2">
                                {$_('courseDashboard.counts', { values: { chats: asst.chat_count, messages: asst.message_count } })}
                            </div>
                        </div>
                    {/each}
                    {#if !(stats.assistants?.length)}
                        <p class="text-sm text-gray-400 italic">{$_('courseDashboard.noAssistants')}</p>
                    {/if}
                </div>
            </div>

            {#if activityInfo.identify_chat_originator}
            <!-- Student Access Log -->
            <div class="bg-white rounded-xl shadow-sm border p-6 mb-6">
                <div class="flex items-center justify-between mb-4">
                    <h2 class="text-lg font-semibold text-gray-900">{$_('courseDashboard.access')}</h2>
                </div>
                {#if studentError}
                        {@render retry($_('courseDashboard.logError'), () => loadStudents(studentPage))}
                    {:else if !students}
                        <p role="status">{$_('courseDashboard.loadingLog')}</p>
                {:else}
                <div class="overflow-x-auto">
                    <table class="w-full text-sm">
                        <thead>
                            <tr class="border-b text-left text-gray-500 text-xs uppercase tracking-wider">
                                <th class="pb-3 pr-4 font-medium">{$_('courseDashboard.student')}</th>
                                <th class="pb-3 pr-4 font-medium">{$_('courseDashboard.first')}</th>
                                <th class="pb-3 pr-4 font-medium">{$_('courseDashboard.last')}</th>
                                <th class="pb-3 pl-4 text-center font-medium">{$_('courseDashboard.visits')}</th>
                            </tr>
                        </thead>
                        <tbody>
                            {#each (students.students || []) as s}
                                <tr class="border-b border-gray-100 hover:bg-gray-50 transition-colors">
                                    <td class="py-3 pr-4 font-medium text-gray-700">{s.name}</td>
                                    <td class="py-3 pr-4 text-gray-600">{formatTime(s.first_access)}</td>
                                    <td class="py-3 pr-4 text-gray-600">{formatTime(s.last_access)}</td>
                                    <td class="py-3 pl-4 text-center text-gray-600 font-medium">{s.access_count}</td>
                                </tr>
                            {/each}
                            {#if !(students.students?.length)}
                                <tr><td colspan="4" class="py-6 text-center text-gray-400 italic">{$_('courseDashboard.emptyLog')}</td></tr>
                            {/if}
                        </tbody>
                    </table>
                </div>
                    {@render pager($_('courseDashboard.access'), studentPage, students.total, loadStudents)}
                    {/if}
            </div>
            {/if}

            <!-- Chat Transcripts -->
            {#if activityInfo.chat_visibility_enabled}
                <div class="bg-white rounded-xl shadow-sm border p-6 mb-6">
                    <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-4">
                        <h2 class="text-lg font-semibold text-gray-900">{$_('courseDashboard.transcripts')}</h2>
                        <div class="flex flex-wrap items-center gap-2">
                            <span class="inline-flex items-center gap-1 text-xs bg-green-100 text-green-700 px-2 py-1 rounded-full font-medium">
                                <svg class="h-3 w-3" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" /><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" /></svg>
                                {$_('courseDashboard.visible')}
                            </span>
                            <a href={exportUrl} download referrerpolicy="no-referrer"
                                class="text-sm font-medium text-blue-700 rounded-lg border border-blue-200 px-3 py-1.5 hover:bg-blue-50">{$_('courseDashboard.export')}</a>
                            <select value={chatFilterAsst} aria-label={$_('courseDashboard.filter')}
                                onchange={(event) => loadChats(1, event.currentTarget.value)} class="text-sm border border-gray-300 rounded-lg px-3 py-1.5 focus:border-blue-500 focus:ring-blue-500 outline-none">
                                <option value="">{$_('courseDashboard.all')}</option>
                                {#each (stats.assistants || []) as asst}
                                    <option value={String(asst.id)}>{shownName(asst.name, assistantNames)}</option>
                                {/each}
                            </select>
                        </div>
                    </div>

                    <p class="text-xs text-gray-500 mb-6 bg-blue-50 p-2 rounded text-blue-800">
                        <strong>{$_('courseDashboard.privacy')}</strong> · {activityInfo.identify_chat_originator ? $_('courseDashboard.named') : $_('courseDashboard.anonymous')}
                    </p>

                    {#if chatError}
                        {@render retry($_('courseDashboard.chatsError'), () => loadChats(chatPage))}
                    {:else if !chatsInfo}
                        <p role="status">{$_('courseDashboard.loadingChats')}</p>
                    {:else}
                    <div class="space-y-3">
                        {#each (chatsInfo.chats || []) as chat}
                            <div class="border border-gray-200 rounded-lg overflow-hidden bg-white hover:border-blue-300 transition-colors">
                                <button type="button" aria-expanded={!!expandedChats[chat.chat_id]} onclick={() => toggleChat(chat.chat_id)}
                                        class="w-full text-left px-4 py-3 bg-gray-50 hover:bg-gray-100 transition-colors flex items-center justify-between group">
                                    <div>
                                        <span class="font-medium text-gray-900 text-sm group-hover:text-blue-700 transition-colors">{chat.title || $_('courseDashboard.untitled')}</span>
                                        <div class="text-xs text-gray-500 mt-1 flex items-center gap-2 flex-wrap">
                                            <span class="bg-gray-200 text-gray-700 px-1.5 py-0.5 rounded font-mono">{(activityInfo.identify_chat_originator && chat.student_name) || $_('courseDashboard.student')}</span>
                                            <span class="text-gray-400">→</span> 
                                            <span class="font-medium text-gray-700">{shownName(chat.assistant_name, assistantNames)}</span>
                                            <span class="text-gray-300">|</span>
                                            {$_('courseDashboard.messageCount', { values: { count: chat.message_count } })}
                                            <span class="text-gray-300">|</span>
                                            {formatTime(chat.updated_at)}
                                        </div>
                                        {#each chat.assigned_pages ?? [] as assignment}
                                            <span class="block text-xs text-gray-700 mt-1 [overflow-wrap:anywhere]" data-assigned-page>
                                                {$_('courseDashboard.pageAssignment', { values: assignment })}
                                            </span>
                                        {/each}
                                    </div>
                                    <svg class="h-5 w-5 text-gray-400 transform transition-transform duration-200 {expandedChats[chat.chat_id] ? 'rotate-180 text-blue-500' : ''}" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 9l-7 7-7-7" />
                                    </svg>
                                </button>
                                
                                {#if expandedChats[chat.chat_id]}
                                    <div class="border-t border-gray-100 bg-white">
                                        {#if transcriptErrors[chat.chat_id]}
                                                {@render retry($_('courseDashboard.transcriptError'), () => loadTranscript(chat.chat_id))}
                                            {:else if !chatTranscripts[chat.chat_id]}
                                                <div class="text-center py-8 text-sm text-gray-500" role="status">
                                                    {$_('courseDashboard.loadingTranscript')}
                                                </div>
                                            {:else}
                                            <div class="p-4 space-y-3 bg-gray-50/50 max-h-[500px] overflow-y-auto">
                                                {#each (chatTranscripts[chat.chat_id]?.messages || []) as msg}
                                                    {@const isUser = msg.role === 'user'}
                                                    {@const bubbleClass = isUser ? 'bg-blue-50 border-l-4 border-blue-500' : 'bg-green-50 border-l-4 border-green-500'}
                                                    {@const speaker = isUser
                                                        ? (activityInfo.identify_chat_originator && (msg.speaker || chatTranscripts[chat.chat_id]?.student_name)) || $_('courseDashboard.student')
                                                        : msg.speaker || $_('courseDashboard.assistant')}
                                                    <div class="{bubbleClass} rounded-r-lg p-3 shadow-sm">
                                                        <div class="text-xs font-semibold {isUser ? 'text-blue-800' : 'text-green-800'} mb-1.5">{speaker}</div>
                                                        <div class="text-sm text-gray-800 whitespace-pre-wrap leading-relaxed">{msg.content}</div>
                                                        {#if msg.interrupted}
                                                            <p class="mt-1 text-xs font-semibold text-amber-800">{$_('transcript.incompleteReply')}</p>
                                                        {/if}
                                                        {#if msg.attachment_count}
                                                            <p class="mt-1 text-xs text-gray-600">{$_('transcript.attachedFiles')} ({msg.attachment_count}) {msg.attachment_types?.join(', ') || ''}</p>
                                                        {/if}
                                                    </div>
                                                {/each}
                                                {#if !(chatTranscripts[chat.chat_id]?.messages?.length)}
                                                    <p class="text-sm text-gray-400 italic py-2 text-center">{$_('courseDashboard.noMessages')}</p>
                                                {/if}
                                            </div>
                                        {/if}
                                    </div>
                                {/if}
                            </div>
                        {/each}
                        {#if !(chatsInfo.chats?.length)}
                            <div class="py-8 text-center bg-gray-50 rounded-lg border border-gray-200 border-dashed">
                                <p class="text-sm text-gray-500 italic">{$_('courseDashboard.noChats')}</p>
                            </div>
                        {/if}
                    </div>

                        {@render pager($_('courseDashboard.transcripts'), chatPage, chatsInfo.total, loadChats)}
                    {/if}
                </div>
            {:else}
                <!-- Visibility disabled state -->
                <div class="bg-white rounded-xl shadow-sm border p-6 mb-6">
                    <h2 class="text-lg font-semibold text-gray-900 mb-3">{$_('courseDashboard.transcripts')}</h2>
                    <div class="flex items-center gap-3 text-gray-500 bg-gray-50 p-4 rounded-lg">
                        <svg class="h-6 w-6 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" /></svg>
                        <div>
                            <p class="text-sm font-medium text-gray-700">{$_('courseDashboard.disabled')}</p>
                            <p class="text-sm mt-0.5">{$_('courseDashboard.disabledDetail')}</p>
                        </div>
                    </div>
                </div>
            {/if}
        {/if}
    </div>
</div>
