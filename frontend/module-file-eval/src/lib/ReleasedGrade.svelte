<script>
	import { _ } from 'svelte-i18n';

	/** @type {{grade: import('./services/assessment').Grade}} */
	let { grade } = $props();
</script>

{#if grade.ai_score != null}
	<p><span class="font-medium">{$_('fileEval.upload.aiGrade')}:</span> {grade.ai_score}/10</p>
{/if}
{#if grade.score != null}
	<p class="text-lg font-bold">{$_('fileEval.upload.grade')}: {grade.score}/10</p>
{/if}
{#if grade.comment?.trim()}
	<p class="font-medium mt-3">{$_('fileEval.upload.feedback')}</p>
	<p class="whitespace-pre-wrap break-words [overflow-wrap:anywhere]" data-released-feedback>{grade.comment}</p>
{/if}
