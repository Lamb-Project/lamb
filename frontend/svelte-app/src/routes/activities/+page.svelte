<script>
  import { user } from '$lib/stores/userStore';
  import { locale } from '$lib/i18n';
  import { apiJson } from '$lib/services/apiClient';
  import { activitiesText, groupActivities } from '$lib/utils/activities';

  /** @type {any[]} */ let activities = $state([]);
  let loading = $state(true);
  let error = $state('');
  let text = $derived(activitiesText($locale));
  let groups = $derived(groupActivities(activities));

  $effect(() => {
    const token = $user.isLoggedIn && $user.token;
    const controller = new AbortController();
    activities = []; error = '';
    loading = !!token;
    if (token) apiJson('/activities', { token, signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) activities = result.activities; })
      .catch(() => { if (!controller.signal.aborted) error = text.error; })
      .finally(() => { if (!controller.signal.aborted) loading = false; });
    return () => controller.abort();
  });
</script>

<svelte:head><title>{text.title} · LAMB</title></svelte:head>
<main class="max-w-6xl mx-auto px-4 py-8">
  <h1 class="text-2xl font-bold text-gray-900">{text.title}</h1>
  <p class="mt-2 text-gray-600">{text.intro} {text.access}</p>
  {#if error}<p role="alert" class="mt-4 p-4 bg-red-50 text-red-800 rounded-lg">{error}</p>{/if}
  {#if loading}<p class="mt-6" role="status">{text.loading}</p>
  {:else if groups.length === 0}<p class="mt-6 text-gray-600">{text.empty}</p>
  {:else}
    {#each groups as group (group.key)}
      <section class="mt-6 border rounded-xl bg-white overflow-hidden">
        <header class="bg-gray-50 px-5 py-4 border-b">
          <p class="text-sm text-gray-600 break-words">{group.lms || text.unknownLms}</p>
          <h2 class="text-lg font-semibold">{group.course || text.unknownCourse}</h2>
        </header>
        <ul class="divide-y">
          {#each group.activities as activity (activity.id)}
            <li class="p-5">
              <div class="min-w-0">
                <h3 class="font-semibold break-words">{activity.activity_name || `#${activity.id}`}</h3>
                <p class="text-sm text-gray-600">{text[activity.activity_type] || activity.activity_type} · {text.owner}: {activity.owner_name}</p>
                <p class="text-sm mt-1 text-gray-600">{text[activity.relationship] || text.catalogue}{activity.status !== 'active' ? ` · ${text.archived}` : ''}</p>
              </div>
            </li>
          {/each}
        </ul>
      </section>
    {/each}
  {/if}
</main>
