<script>
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import { base } from '$app/paths';
  import { user } from '$lib/stores/userStore';
  import PromptTemplatesContent from '$lib/components/promptTemplates/PromptTemplatesContent.svelte';

  let ready = $state(false);
  onMount(() => {
    if (!$user.isLoggedIn) {
      void goto(`${base}/`);
      return;
    }
    ready = true;
  });
</script>

{#if ready && $user.isLoggedIn}
  <div class="min-h-screen bg-gray-50 py-8">
    <div class="w-full mx-auto">
      <PromptTemplatesContent standalone />
    </div>
  </div>
{/if}
