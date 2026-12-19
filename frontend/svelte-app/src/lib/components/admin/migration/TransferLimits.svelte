<script lang="ts">
    import { _ } from '$lib/i18n';
    import type { PublicationPolicy } from './migration';

    let { policy }: { policy: PublicationPolicy } = $props();
</script>

<div class="my-2 text-sm" data-publication-policy>
    <p>{$_('admin.organizations.transfer.destinationLimit', { values: { n: policy.destination_limit } })}</p>
    {#if policy.source_overrides}
        <p>{$_('admin.organizations.transfer.localLimits', { values: { n: policy.source_overrides } })}</p>
    {/if}
</div>
