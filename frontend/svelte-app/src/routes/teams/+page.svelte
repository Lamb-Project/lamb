<script lang="ts">
    import { onMount } from 'svelte';
    import { base } from '$app/paths';
    import { user } from '$lib/stores/userStore';
    import { locale } from '$lib/i18n';
    import { teamText } from '$lib/utils/teams';
    import type { Team } from '$lib/session/team';
    import {
        listTeams, createTeam, joinTeam, enterTeam, teamChoices, details, changes, invitation,
        removeMember, setCoOwner, type TeamDetail, type EventRecord
    } from '$lib/services/teams';

    let t = $derived(teamText($locale));
    let name = $state('');
    let code = $state('');
    let canCreate = $state(false);
    let list = $state<Team[]>([]);
    let selected = $state<TeamDetail | null>(null);
    let invited = $derived(selected?.invitations.some(i => i.activity_id === 0));
    let history = $state<EventRecord[]>([]);
    let more = $state(false);
    let generated = $state('');
    let confirming = $state<number | null>(null);
    let copied = $state(false);
    let busy = $state(false);
    type Task = () => Promise<void>;
    type Issue = { id?: number; message: 'error' | 'openFailed' | 'checkChange' | 'savedChange'; read?: Task };
    let problem = $state<Issue | null>(null);
    let focusId = $state<number | null>(null);
    let copyFailed = $state(false);
    let needsRefresh = $derived(problem?.message === 'checkChange' || problem?.message === 'savedChange');
    let blocked = $derived(busy || needsRefresh);

    // Keep only the read in the retry button. A lost reply can still mean the
    // Team was created, the invitation rotated or the member removed.
    async function run(read: Task, id?: number, change?: Task) {
        if (blocked) return;
        busy = true;
        problem = null;
        let message: Issue['message'] = 'error';
        try {
            if (change) {
                message = 'checkChange';
                await change();
                message = 'savedChange';
            }
            await read();
        } catch {
            problem = { id, message, read };
        } finally { busy = false; }
    }

    async function retry() {
        if (busy || !problem?.read) return;
        busy = true;
        try {
            await problem.read();
            problem = null;
        } catch {
            // Keep the original warning and the same read until it succeeds.
        } finally { busy = false; }
    }

    async function enter(id: number) {
        if (blocked) return;
        busy = true;
        problem = null;
        try { await enterTeam(id); }
        catch { problem = { id, message: 'openFailed' }; }
        finally { busy = false; }
    }

    async function load() {
        const data = await listTeams();
        list = data.teams;
        teamChoices.set(data.teams);
        canCreate = data.can_create;
    }

    function close() {
        generated = '';
        copied = copyFailed = false;
        problem = null;
        selected = null;
        confirming = null;
        history = [];
    }

    async function manage(id: number) {
        const [result, records] = await Promise.all([details(id), changes(id)]);
        selected = result;
        history = records;
        more = records.length === 100;
    }

    function create() {
        let created: number | undefined;
        return run(async () => {
            await load();
            if (created) await manage(created);
        }, undefined, async () => {
            const team = await createTeam(name.trim());
            name = '';
            close();
            focusId = created = team.team_id;
        });
    }

    function join() {
        return run(load, undefined, async () => {
            const team = await joinTeam(code.trim());
            code = '';
            close();
            focusId = team.team_id;
        });
    }

    function issue(id: number, revoke: boolean) {
        return run(() => manage(id), id, async () => {
            generated = '';
            copied = copyFailed = false;
            generated = (await invitation(id, revoke))?.code || '';
        });
    }

    async function copy() {
        if (busy) return;
        busy = true;
        copied = copyFailed = false;
        try {
            await navigator.clipboard.writeText(generated);
            copied = true;
        } catch { copyFailed = true; }
        finally { busy = false; }
    }

    function delegate(id: number, member: number, enabled: boolean) {
        return run(() => manage(id), id, async () => {
            confirming = null;
            await setCoOwner(id, member, enabled);
        });
    }

    function remove(id: number, member: number) {
        return run(() => manage(id), id, async () => {
            confirming = null;
            await removeMember(id, member);
        });
    }

    async function earlier(id: number) {
        const older = await changes(id, history[history.length - 1].id);
        more = older.length === 100;
        history = [...history, ...older];
    }

    function action(text: string, value: Record<string, string>) {
        return Object.hasOwn(value, text) ? value[text] : text.replaceAll('_', ' ');
    }

    onMount(() => { void run(load); });
</script>

{#snippet recovery(id?: number)}
    {#if problem && problem.id === id}
        <div role="alert" class="my-3 flex flex-wrap items-center gap-3 text-red-800">
            {t[problem.message]}
            {#if problem.read}
                <button disabled={busy} onclick={retry}>{problem.message === 'checkChange' ? t.refreshTeam : t.retry}</button>
            {/if}
        </div>
    {/if}
{/snippet}

<svelte:head><title>{t.teams} | LAMB</title></svelte:head>
<div class="mx-auto max-w-5xl space-y-5 px-4" data-team-page>
    <div>
        <a href={base + '/assistants'} class="text-sm font-medium text-[#19629a] hover:underline">
            {$user.data?.organization?.name || ''} › {t.mine}
        </a>
        <h1 class="mt-1 text-2xl font-bold text-slate-900">{t.welcome}</h1>
        <p class="mt-2 text-sm text-slate-700">{t.lead}</p>
        <p class="mt-1 text-sm text-slate-700">{t.trust}</p>
    </div>

    <div class="grid gap-4 md:grid-cols-2">
        {#if canCreate}
            <form data-create-team class="card" onsubmit={e => { e.preventDefault(); void create(); }}>
                <h2>{t.newTeam}</h2>
                <label>{t.name}
                    <input bind:value={name} maxlength="100" required autocomplete="off" />
                </label>
                <button class="primary" type="submit" disabled={blocked || !name.trim()}>{t.create}</button>
            </form>
        {/if}
        <form data-join-team class="card" onsubmit={e => { e.preventDefault(); void join(); }}>
            <h2>{t.join}</h2>
            <label>{t.code}
                <input bind:value={code} type="text" required maxlength="96" autocomplete="off" spellcheck="false"
                    placeholder="TEAM-XXXX-XXXX-XXXX-XXXX" />
            </label>
            <button type="submit" class="primary" disabled={blocked || !code.trim()}>{t.accept}</button>
        </form>
    </div>

    {@render recovery()}
    <section class="space-y-3" aria-busy={busy}>
        <h2>{t.teams}</h2>
        {#if busy}<p role="status">{t.busy}</p>{/if}
        {#if !list.length && !busy && !problem}<p>{t.empty}</p>{/if}
        {#each list as team (team.team_id)}
            {@const id = team.team_id}
            <article data-team-id={id} class="card" class:recent={focusId === id}>
                {@render recovery(id)}
                <div class="flex flex-wrap items-center justify-between gap-3">
                    <div class="min-w-0">
                        <p class="text-xs font-medium text-slate-600">{team.organization_name} · {team.role === 'owner' ? t.owner : t.member}</p>
                        <h3 class="break-words text-lg font-semibold">{team.name}</h3>
                    </div>
                    <div class="flex flex-wrap items-center gap-2">
                        {#if team.role === 'owner'}
                            <button disabled={blocked} aria-expanded={selected?.team_id === id} data-manage-team
                                onclick={() => { const show = selected?.team_id !== id; close(); if (show) void run(() => manage(id), id); }}>
                                {selected?.team_id === id ? t.close : t.show}
                            </button>
                        {/if}
                        <button class="primary" data-enter-team disabled={blocked} onclick={() => enter(id)}>{t.start}</button>
                    </div>
                </div>
                {#if selected?.team_id === id}
                    <div class="mt-5 grid gap-6 border-t border-slate-200 pt-4 md:grid-cols-2">
                        <div>
                            <h4>{t.invite}</h4>
                            <p class="mb-3 text-sm text-slate-600">{t.hint}</p>
                            {#if generated}
                                <p class="text-sm font-medium">{t.once}</p>
                                <div class="my-3 flex flex-wrap items-center gap-2">
                                    <code class="select-all rounded bg-blue-50 p-2 text-sm font-bold text-sky-900" data-team-code>{generated}</code>
                                    <button onclick={copy} disabled={busy}>{copied ? t.copied : t.copy}</button>
                                </div>
                                {#if copyFailed}<p role="alert" class="mb-3 text-sm text-red-800">{t.copyFailed}</p>{/if}
                            {:else if invited}
                                <p class="mb-3 text-sm text-emerald-800">{t.live}</p>
                            {/if}
                            <div class="flex flex-wrap gap-2">
                                <button data-issue-code onclick={() => issue(id, false)} disabled={blocked}>{invited ? t.rotate : t.make}</button>
                                {#if invited}
                                    <button class="danger" data-revoke-code onclick={() => issue(id, true)} disabled={blocked}>{t.revoke}</button>
                                {/if}
                            </div>
                        </div>
                        <div>
                            <h4>{t.people}</h4>
                            <ul class="divide-y divide-slate-100">
                                {#each selected.members as person (person.id)}
                                    <li class="py-2 text-sm" data-member-id={person.id}>
                                        <div class="flex flex-wrap items-center justify-between gap-2">
                                            <div>
                                                <strong>{person.display_name}</strong>
                                                <span class="text-xs text-slate-600">#{person.id} · {person.co_owner ? t.coOwner : person.role === 'owner' ? t.owner : action(person.kind, t)}</span>
                                            </div>
                                            {#if person.kind === 'instructor' && person.role === 'member' && confirming !== person.id && selected.members.some(m => m.id === selected?.member_id && m.role === 'owner')}
                                                <button disabled={blocked} data-delegate onclick={() => delegate(id, person.id, !person.co_owner)}>{person.co_owner ? t.demote : t.promote}</button>
                                            {/if}
                                            {#if !person.co_owner && person.role !== 'owner' && confirming !== person.id}
                                                <button disabled={blocked} data-remove onclick={() => confirming = person.id}>{t.remove}</button>
                                            {/if}
                                        </div>
                                        {#if confirming === person.id}
                                            <div class="mt-3 space-y-2 bg-orange-50 p-3">
                                                <p>{t.sure}</p>
                                                <button disabled={blocked} class="danger" data-confirm-remove onclick={() => remove(id, person.id)}>{t.remove}</button>
                                                <button disabled={busy} onclick={() => confirming = null}>{t.cancel}</button>
                                            </div>
                                        {/if}
                                    </li>
                                {/each}
                            </ul>
                        </div>
                    </div>
                    <div class="mt-4 border-t border-slate-200 pt-4" data-team-history>
                        <h4>{t.history}</h4>
                        <ul class="max-h-80 divide-y divide-slate-100 overflow-auto">
                            {#each history as event (event.id)}
                                <li class="grid gap-1 py-2 text-sm sm:grid-cols-[10rem_1fr_2fr]">
                                    <time class="text-xs text-slate-500" datetime={new Date(event.created_at * 1000).toISOString()}>
                                        {new Date(event.created_at * 1000).toLocaleString($locale || 'en')}
                                    </time>
                                    <span class="break-words">{event.display_name} <small>#{event.member_id}</small></span>
                                    <span class="break-words">
                                        {action(event.event, t)}
                                        {#if event.resource}<small> · {event.resource}</small>{/if}
                                        {#if event.status >= 400}<span class="text-red-700">({event.status})</span>{/if}
                                    </span>
                                </li>
                            {/each}
                        </ul>
                        {#if more}<button disabled={blocked} onclick={() => run(() => earlier(id), id)}>{t.past}</button>{/if}
                    </div>
                {/if}
            </article>
        {/each}
    </section>
</div>

<style>
    .card { padding: 1.25rem; border: 1px solid #dfe5eb; border-radius: .6rem; background: white; }
    .recent { border-color: #2271b3; }
    h2 { font-size: 1.1rem; font-weight: 650; color: #173f64; }
    h4 { margin: 0 0 .4rem; font-weight: 600; }
    label { display: block; margin: .85rem 0; font-size: .875rem; font-weight: 500; }
    input { display: block; width: 100%; margin-top: .3rem; padding: .5rem; border: 1px solid #94a3b8; border-radius: .35rem; }
    button { padding: .45rem .8rem; color: #194f7c; border-radius: .4rem; border: 1px solid #adc3d3; font-weight: 600; font-size: .875rem; }
    button:hover { background-color: #f0f7ff; }
    button.primary { color: white; border-color: #19639f; background-color: #19639f; }
    button.primary:hover { background-color: #134a78; }
    button.danger { background: white; color: #ab2d1f; border-color: #e6a599; }
    button:disabled { opacity: .55; cursor: default; }
    button:focus-visible, input:focus-visible { outline: 2px solid #19639f; outline-offset: 2px; }
</style>
