<script>
    import { onMount } from 'svelte';
    import { base } from '$app/paths';
    import { _ } from '$lib/i18n';
    import { apiJson } from '$lib/services/apiClient';
    import { user } from '$lib/stores/userStore';
    import { sidebarOpen, sidebarMobile } from '$lib/stores/aacStore.svelte';

    /** @typedef {{ id: string, settings_path: string }} Reminder */
    /** @type {Reminder | null} */
    let reminder = $state(null);
    let refresh = $state(0);
    $effect(() => {
        const token = $user.token;
        const open = $sidebarOpen;
        refresh;
        reminder = null;
        if (!token || !open) return;
        const controller = new AbortController();
        apiJson('/aac/admin-reminders', { token, signal: controller.signal })
            .then(data => {
                if (!controller.signal.aborted) reminder = data.reminders.find((/** @type {Reminder} */ item) => item.id === 'lms_origin_unset') || null;
            })
            .catch(() => { /* Retry on panel reopen, focus or a settings save. */ });
        return () => controller.abort();
    });
    function check() { refresh += 1; }
    onMount(() => {
        window.addEventListener('lamb-lti-access-changed', check);
        return () => window.removeEventListener('lamb-lti-access-changed', check);
    });
</script>

<svelte:window onfocus={check} />
{#if reminder}
    <section class="reminder" aria-label={$_('legatusPanel.reminder')} data-aac-reminder="lms-origin">
        <strong>{$_('ltiAccess.reminderTitle')}</strong>
        <p>{$_('ltiAccess.reminderBody')}</p>
        <a href={`${base}${reminder.settings_path}`} data-sveltekit-reload onclick={() => { if ($sidebarMobile) sidebarOpen.set(false); }}>{$_('ltiAccess.reminderLink')}</a>
    </section>
{/if}

<style>
    .reminder { flex-shrink: 0; margin: 8px 12px; padding: 12px; border: 1px solid #c6d6e5; border-radius: 8px; background: #f4f8fb; color: #173f64; font-size: 13px; line-height: 1.5; }
    p { margin: 4px 0 8px; }
    a { font-weight: 600; text-decoration: underline; }
</style>
