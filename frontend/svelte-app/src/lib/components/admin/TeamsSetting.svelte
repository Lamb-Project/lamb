<script lang="ts">
    import { onMount } from 'svelte';
    import { locale } from '$lib/i18n';
    import { teamSettings } from '$lib/services/teams';
    import { teamText } from '$lib/utils/teams';
    import { user } from '$lib/stores/userStore';
    import TeamDirectory from './TeamDirectory.svelte';

    let { org }: { org: string } = $props();
    let t = $derived(teamText($locale));
    let active = $state<boolean | null>(null);
    let busy = $state(false);
    let error = $state(false);
    let saved = $state(false);

    async function update(value?: boolean) {
        if (busy) return;
        busy = true;
        saved = error = false;
        const previous = active;
        if (value !== undefined) active = value;
        try {
            active = (await teamSettings(org, value)).enabled;
            saved = value !== undefined;
        } catch { active = previous; error = true; }
        finally { busy = false; }
    }

    onMount(() => { void update(); });
</script>

<section class="mb-6 rounded-lg bg-white p-6 shadow" data-teams-policy>
    <h3 class="mb-3 text-lg font-medium">{t.teams}</h3>
    <label class="flex items-center gap-2 font-medium">
        <input type="checkbox" class="h-4 w-4" checked={!!active} disabled={busy || active === null}
            onchange={(e) => void update(e.currentTarget.checked)} />
        {t.setting}
    </label>
    <p class="mt-1 text-sm text-gray-600">{t.settingHint}</p>
    {#if saved}<p role="status" class="mt-2 text-sm text-emerald-700">{t.saved}</p>{/if}
    {#if error}
        <p role="alert" class="mt-2 text-sm text-red-700">{t.error} <button type="button" class="underline" onclick={() => update()}>{t.retry}</button></p>
    {/if}
    {#if $user.token}
        {#key org}
            {#key $user.token}
                <TeamDirectory {org} token={$user.token} />
            {/key}
        {/key}
    {/if}
</section>
