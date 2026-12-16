<script lang="ts">
    import { _ } from '$lib/i18n';
    import { setImageAccess } from '$lib/services/imageSettings';

    type User = {
        id: number;
        email: string;
        user_type: string;
        image_default?: boolean;
        image_access?: boolean | null;
    };
    let {user, orgSlug = null, saved}: {
        user: User; orgSlug?: string | null; saved: () => void;
    } = $props();

    let saving = $state(false);
    let error = $state(false);
    let request: AbortController;
    $effect(() => {
        user.id;
        orgSlug;
        const controller = request = new AbortController();
        saving = error = false;
        return () => controller.abort();
    });

    async function apply(event: Event) {
        const select = event.currentTarget as HTMLSelectElement;
        const enabled = select.value === 'inherit' ? null : select.value === 'allow';
        const {signal} = request;
        saving = true;
        error = false;
        try {
            await setImageAccess(user.id, enabled, orgSlug, signal);
            if (!signal.aborted) saved();
        } catch {
            if (!signal.aborted) {
                select.value = choice;
                error = true;
            }
        } finally {
            if (!signal.aborted) saving = false;
        }
    }

    const choice = $derived(user.image_access == null ? 'inherit' : user.image_access ? 'allow' : 'block');
</script>

{#if user.user_type !== 'end_user'}
    <label class="mt-2 block text-xs text-gray-700">
        {$_('imageAccess.access')}
        <span class="sr-only">{user.email}</span>
        <select value={choice} disabled={saving} onchange={apply}
            class="block border rounded bg-white mt-1 p-1 max-w-[14rem] disabled:opacity-60">
            <option value="inherit">{$_(user.image_default ? 'imageAccess.inheritOn' : 'imageAccess.inheritOff')}</option>
            <option value="allow">{$_('imageAccess.allow')}</option>
            <option value="block">{$_('imageAccess.block')}</option>
        </select>
    </label>
    {#if error}<p role="alert" class="mt-1 text-xs text-red-700">{$_('imageAccess.failed')}</p>{/if}
{/if}
