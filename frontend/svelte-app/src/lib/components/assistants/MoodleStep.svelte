<!-- What the teacher does in the LMS once an assistant is published. -->
<script>
	import { _ } from '$lib/i18n';

	/** @type {{ assistant: Record<string, any>, serverUrl?: string }} */
	let { assistant, serverUrl = '' } = $props();

	/** @param {string} key */
	const text = (key) => $_('assistants.detail.' + key, { values: { name: assistant.name } });
	const olderDetails = $derived([
		['ltiToolUrl', `${serverUrl}/lamb/v1/lti_users/lti`],
		['ltiConsumerKey', assistant.oauth_consumer_name || ''],
		['ltiSecret', text('olderSecret')]
	]);
</script>

<section class="p-4 border border-blue-200 rounded bg-blue-50 text-sm text-blue-900 break-words" data-testid="moodle-step">
	<h3 class="text-lg font-semibold mb-2">{text('moodleTitle')}</h3>
	<p>{text('moodleIntro')}</p>
	<ol class="list-decimal pl-5 mt-2 space-y-1">
		<li>{text('moodleAdd')}</li>
		<li>{text('moodleOpen')}</li>
		<li>{text('moodleSelect')}</li>
	</ol>
	{#if assistant.older_lti_link}
		<details class="mt-3" data-testid="older-link">
			<summary class="cursor-pointer font-medium">{text('olderTitle')}</summary>
			<p class="mt-2">{text('olderHelp')}</p>
			<dl class="mt-2 space-y-1">
				{#each olderDetails as [label, value] (label)}
					<div>
						<dt class="inline font-medium">{text(label)}:</dt>
						<dd class="inline"><code class="bg-blue-100 px-1 rounded">{value}</code></dd>
					</div>
				{/each}
			</dl>
		</details>
	{/if}
</section>
