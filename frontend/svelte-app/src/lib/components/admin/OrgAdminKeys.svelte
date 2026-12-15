<script>
    // Keys administrators issue for applications (access design of 13 December 2026, decision 3).
    import { locale } from '$lib/i18n';
    import { apiJson } from '$lib/services/apiClient';
    import { adminKeysText } from '$lib/utils/adminKeysText';
    let { orgSlug = null } = $props();
    const text = $derived(adminKeysText($locale));
    const query = $derived(orgSlug ? `?org=${encodeURIComponent(orgSlug)}` : '');
    /** @type {import('$lib/services/apiKeysService').KeyAssistant[]} */
    let assistants = $state([]);
    /** @type {number[]} */
    let chosen = $state([]);
    /** @type {import('$lib/services/apiKeysService').AccessKey[]} */
    let keys = $state([]);
    /** @type {{api_key: string} | null} */
    let created = $state(null);
    let label = $state(''), days = $state('90');
    let loaded = $state(false), busy = $state(false), error = $state(''), copied = $state(false);
    const names = $derived(Object.fromEntries(assistants.map(a => [a.id, a.name])));
    async function load() {
        const listing = await apiJson(`/admin/org-admin/keys${query}`);
        assistants = listing.assistants || []; keys = listing.keys || [];
    }
    $effect(() => {
        query;
        loaded = false; error = '';
        load().then(() => { loaded = true; }).catch(() => { error = text.error; });
    });
    /** @param {SubmitEvent} event */
    async function issue(event) {
        event.preventDefault();
        busy = true; error = ''; copied = false;
        try {
            created = await apiJson(`/admin/org-admin/keys${query}`, { method: 'POST', body: JSON.stringify({
                label: label.trim() || null, assistant_ids: chosen, expires_in_days: Number(days) }) });
            label = ''; chosen = [];
            await load();
        } catch (_) { error = text.error; }
        finally { busy = false; }
    }
    /** @param {import('$lib/services/apiKeysService').AccessKey} key */
    async function revoke(key) {
        if (!confirm(text.confirmRevoke)) return;
        error = '';
        try { await apiJson(`/admin/org-admin/keys/${key.id}${query}`, { method: 'DELETE' }); await load(); }
        catch (_) { error = text.error; }
    }
    async function copy() {
        if (!created) return;
        try { await navigator.clipboard.writeText(created.api_key); copied = true; } catch (_) { copied = false; }
    }
    /** @param {number | null} seconds */
    const when = seconds => seconds
        ? new Intl.DateTimeFormat($locale || 'en', { dateStyle: 'medium', timeStyle: 'short' }).format(new Date(seconds * 1000)) : text.never;
    /** @param {import('$lib/services/apiKeysService').AccessKey} key */
    const standing = key => key.status !== 'active' ? text.revoked : key.expires_at && key.expires_at * 1000 < Date.now() ? text.expired : text.active;
    const validDays = $derived(/^\d+$/.test(String(days)) && Number(days) >= 1 && Number(days) <= 365);
</script>

<div class="bg-white overflow-hidden shadow rounded-lg mb-6" data-org-admin-keys>
    <div class="px-4 py-5 sm:p-6">
        <h3 class="text-lg leading-6 font-medium text-gray-900 mb-2">{text.title}</h3>
        <p class="text-sm text-gray-600 mb-4">{text.intro}</p>
        {#if error}<p class="mb-3 text-red-700" role="alert">{error}</p>{/if}
        {#if created}
            <div class="mb-4 p-3 border border-green-500 bg-green-50 rounded" aria-live="polite" data-admin-new-key>
                <p class="font-semibold">{text.created}</p>
                <code class="block my-2 break-all text-sm">{created.api_key}</code>
                <button type="button" class="bg-brand text-white py-1 px-3 rounded" onclick={copy}>{copied ? text.copied : text.copy}</button>
                <button type="button" class="ml-2 bg-gray-500 text-white py-1 px-3 rounded" onclick={() => { created = null; }}>{text.done}</button>
            </div>
        {/if}
        <form onsubmit={issue} class="flex flex-wrap gap-4 items-end">
            <label class="flex flex-col text-sm">{text.label}<input class="border border-gray-300 rounded p-2" bind:value={label} maxlength="100" /></label>
            <label class="flex flex-col text-sm">{text.days}<input class="border border-gray-300 rounded p-2 w-28" inputmode="numeric" bind:value={days} /></label>
            <fieldset class="basis-full border border-gray-200 rounded p-3 flex flex-wrap gap-x-4 gap-y-1">
                <legend class="text-sm px-1">{text.choose}</legend>
                {#each assistants as assistant (assistant.id)}
                    <label class="flex items-center gap-2 text-sm"><input type="checkbox" value={assistant.id} bind:group={chosen} />{assistant.name}</label>
                {:else}
                    <p class="text-sm text-gray-500">{text.none}</p>
                {/each}
            </fieldset>
            <button type="submit" disabled={!loaded || busy || !chosen.length || !validDays}
                    class="bg-brand hover:bg-brand-hover text-white font-bold py-2 px-4 rounded disabled:opacity-60">{text.create}</button>
        </form>
        {#if loaded && !keys.length}
            <p class="mt-4 text-sm text-gray-600">{text.empty}</p>
        {:else if keys.length}
            <div class="mt-4 overflow-x-auto">
                <table class="min-w-full text-sm">
                    <thead><tr class="text-left border-b"><th class="p-2">{text.prefix}</th><th class="p-2">{text.label}</th><th class="p-2">{text.opens}</th>
                        <th class="p-2">{text.status}</th><th class="p-2">{text.createdAt}</th><th class="p-2">{text.lastUsed}</th><th class="p-2">{text.expiresAt}</th><th></th></tr></thead>
                    <tbody>
                        {#each keys as key (key.id)}
                            <tr class="border-b" data-admin-key={key.id}>
                                <td class="p-2"><code>{key.key_prefix}…</code></td>
                                <td class="p-2">{key.label || ''}</td>
                                <td class="p-2">{(key.assistant_ids || []).map(id => names[id] || '#' + id).join(', ')}</td>
                                <td class="p-2">{standing(key)}</td>
                                <td class="p-2 whitespace-nowrap">{when(key.created_at)}</td>
                                <td class="p-2 whitespace-nowrap">{when(key.last_used_at)}</td>
                                <td class="p-2 whitespace-nowrap">{when(key.expires_at)}</td>
                                <td class="p-2">{#if key.status === 'active'}<button type="button" class="bg-red-700 text-white py-1 px-3 rounded" onclick={() => revoke(key)}>{text.revoke}</button>{/if}</td>
                            </tr>
                        {/each}
                    </tbody>
                </table>
            </div>
        {/if}
    </div>
</div>
