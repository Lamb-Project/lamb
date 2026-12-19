<script>
    import { workspace } from '$lib/session/team';
	import { onMount } from 'svelte';
	import {
		getScenarios, createScenario, deleteScenario,
		runTests, getRuns, evaluateRun, getEvaluations, inspectQuestion
	} from '$lib/services/testService';
	import { _ } from 'svelte-i18n';
	import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    import { locale } from 'svelte-i18n';
    import { executionText } from '$lib/utils/aacExecutionText';
    const evaluationLabels = $derived(executionText($locale));

	/** @type {{ assistantId: number, readOnly?: boolean, onLaunchSkill?: (skill: string) => void }} */
	let { assistantId, readOnly = false, onLaunchSkill = () => {} } = $props();

	/** @type {Array} */
	let scenarios = $state([]);
	/** @type {Array} */
	let runs = $state([]);
	/** @type {Array} */
	let evaluations = $state([]);

	let loading = $state(true);
	let running = $state(false);
	let error = $state('');

	// Add scenario form
	let showAddForm = $state(false);
	let newTitle = $state('');
	let newMessage = $state('');
	let newType = $state('single_turn');
	let newExpected = $state('');

	let question = $state('');
	let inspecting = $state(false);
	let inspectError = $state(false);
	/** @type {Array<{role: string, content: unknown}>} */
	let prepared = $state([]);

	async function preview() {
		inspecting = true;
		inspectError = false;
		prepared = [];
		try {
			prepared = await inspectQuestion(assistantId, question);
		} catch {
			inspectError = true;
		} finally {
			inspecting = false;
		}
	}

	// Evaluation form
	let evaluatingRunId = $state(null);
	let evalVerdict = $state('');
	let evalNotes = $state('');

	// Expanded run detail
    /** @type {string|null} */
	let expandedRunId = $state(null);

	// --- Delete Scenario Confirmation Modal ---
	let showDeleteScenarioModal = $state(false);
	/** @type {number | null} */
	let scenarioToDelete = $state(null);

	let isMounted = true;
	let loadId = 0;
	onMount(() => {
		expandedRunId = new URLSearchParams(window.location.search).get('aacRun');
		void loadData();
		// LAMB LEGATUS added, ran or evaluated this assistant's tests: show them.
		/** @param {Event} event */
		const reload = (event) => {
			const changed = /** @type {CustomEvent} */ (event).detail?.assistantId;
			if (changed === undefined || Number(changed) === Number(assistantId)) void loadData();
		};
		window.addEventListener('lamb-tests-changed', reload);
		return () => {
			isMounted = false;
			window.removeEventListener('lamb-tests-changed', reload);
		};
	});

	async function loadData() {
		const run = ++loadId;
		loading = true;
		error = '';
		try {
			const data = await Promise.all([
				getScenarios(assistantId),
				getRuns(assistantId),
				getEvaluations(assistantId),
			]);
			if (!isMounted || run !== loadId) return;
			[scenarios, runs, evaluations] = data;
		} catch (e) {
			if (isMounted && run === loadId) {
				scenarios = [];
				runs = [];
				evaluations = [];
				prepared = [];
				error = e instanceof Error ? e.message : String(e);
			}
		} finally {
			if (isMounted && run === loadId) loading = false;
		}
	}

	async function handleAddScenario() {
		if (!newTitle.trim() || !newMessage.trim()) return;
		try {
			await createScenario(assistantId, {
				title: newTitle,
				message: newMessage,
				scenario_type: newType,
				expected_behavior: newExpected,
			});
			showAddForm = false;
			newTitle = ''; newMessage = ''; newExpected = '';
			await loadData();
		} catch (e) {
			error = e.message;
		}
	}

	async function handleDeleteScenario(scenarioId) {
		scenarioToDelete = scenarioId;
		showDeleteScenarioModal = true;
	}

	async function confirmDeleteScenario() {
		if (!scenarioToDelete) return;
		showDeleteScenarioModal = false;
		const id = scenarioToDelete;
		scenarioToDelete = null;
		try {
			await deleteScenario(assistantId, id);
			await loadData();
		} catch (e) {
			error = e.message;
		}
	}

	async function handleRunAll(bypass = false) {
		running = true;
		error = '';
		try {
			await runTests(assistantId, { bypass });
			await loadData();
		} catch (e) {
			error = e.message;
		}
		running = false;
	}

	async function handleRunSingle(scenarioId, bypass = false) {
		running = true;
		error = '';
		try {
			await runTests(assistantId, { scenarioId, bypass });
			await loadData();
		} catch (e) {
			error = e.message;
		}
		running = false;
	}

	async function handleEvaluate() {
		if (!evaluatingRunId || !evalVerdict) return;
		try {
			await evaluateRun(assistantId, evaluatingRunId, {
				verdict: evalVerdict,
				notes: evalNotes,
			});
			evaluatingRunId = null;
			evalVerdict = ''; evalNotes = '';
			await loadData();
		} catch (e) {
			error = e.message;
		}
	}

	function getEvalForRun(runId) {
		return evaluations.find(e => e.test_run_id === runId);
	}

	function getScenarioTitle(scenarioId) {
		const s = scenarios.find(s => s.id === scenarioId);
		return s ? s.title : scenarioId?.slice(0, 8) || $_('assistantTestCases.adhoc');
	}

	function toggleRunDetail(runId) {
		expandedRunId = expandedRunId === runId ? null : runId;
	}

	const TYPE_BADGES = $derived({
		single_turn: { label: $_('assistantTestCases.normal'), color: 'bg-blue-100 text-blue-700' },
		multi_turn: { label: $_('assistantTestCases.multi'), color: 'bg-purple-100 text-purple-700' },
		adversarial: { label: $_('assistantTestCases.adversarial'), color: 'bg-red-100 text-red-700' },
	});

	const VERDICT_BADGES = $derived({
		good: { label: '👍 ' + $_('assistantTestCases.good'), color: 'bg-green-100 text-green-700' },
		bad: { label: '👎 ' + $_('assistantTestCases.bad'), color: 'bg-red-100 text-red-700' },
		mixed: { label: '🤔 ' + $_('assistantTestCases.mixed'), color: 'bg-yellow-100 text-yellow-700' },
	});
</script>
{#if !loading && !error}<span hidden data-aac-resource="assistant" data-aac-id={assistantId} data-aac-tab="tests"></span>{/if}


<div class="px-6 py-4 space-y-6">
	{#if error}
		<div class="bg-red-50 border border-red-200 text-red-700 px-4 py-2 rounded text-sm">
			{error}
			<button class="ml-2 underline" onclick={() => error = ''}>{$_('assistantTestCases.dismiss')}</button>
		</div>
	{/if}

	{#if loading}
		<p class="text-gray-500">{$_('assistantTestCases.loading')}</p>
	{:else}
		<details class="rounded-lg border border-gray-200 bg-white p-4" data-testid="prompt-preview">
			<summary class="cursor-pointer font-semibold text-gray-800">{$_('sharedActivity.inspect')}</summary>
			<p class="my-2 text-sm text-gray-600">{$_('sharedActivity.inspectHelp')}</p>
			<label class="block text-sm font-medium">
				{$_('sharedActivity.question')}
				<textarea class="my-2 block w-full rounded-md border-gray-300 text-sm" rows="2"
					bind:value={question} disabled={inspecting} oninput={() => { prepared = []; inspectError = false; }}></textarea>
			</label>
			<button type="button" class="rounded-md border border-blue-200 bg-blue-50 px-3 py-1.5 text-sm font-medium text-blue-800 disabled:opacity-50"
				disabled={!question.trim() || inspecting} onclick={preview}>
				{inspecting ? $_('assistantTestCases.loading') : $_('sharedActivity.prepare')}
			</button>
			{#if inspectError}<p class="mt-2 text-red-700" role="alert">{$_('sharedActivity.inspectFailed')}</p>{/if}
			<div aria-live="polite">
				{#each prepared as message}
					<div class="mt-3 rounded-md border-l-4 p-3 text-gray-900 {message.role === 'system' ? 'border-violet-500 bg-violet-50' : 'border-teal-500 bg-teal-50'}">
						<strong class="text-sm">{message.role === 'system' ? $_('sharedActivity.instructions') : message.role === 'user' ? $_('sharedActivity.input') : message.role}</strong>
						<div class="mt-1 whitespace-pre-wrap break-words text-sm">{typeof message.content === 'string' ? message.content : JSON.stringify(message.content, null, 2)}</div>
					</div>
				{/each}
			</div>
		</details>

		<!-- Scenarios Section -->
		<div>
			<div class="flex items-center justify-between mb-3">
				<h3 class="text-lg font-semibold text-gray-800">
					{$_('assistantTestCases.title')} ({scenarios.length})
				</h3>
				{#if !readOnly}
				<div class="flex gap-2">
					<button
						onclick={() => showAddForm = !showAddForm}
						class="px-3 py-1.5 text-sm font-medium rounded-md bg-blue-50 text-blue-700 hover:bg-blue-100 border border-blue-200"
					>
						+ {$_('assistantTestCases.add')}
					</button>
				</div>
				{/if}
			</div>

			{#if !readOnly && showAddForm}
				<div data-aac-edit-form class="bg-gray-50 border rounded-lg p-4 mb-4 space-y-3">
					<input bind:value={newTitle} aria-label={$_('assistantTestCases.caseTitle')} placeholder={$_('assistantTestCases.titlePrompt')}
						class="w-full px-3 py-2 border rounded text-sm" />
					<textarea bind:value={newMessage} aria-label={$_('assistantTestCases.caseMessage')} placeholder={$_('assistantTestCases.messagePrompt')}
						rows="2" class="w-full px-3 py-2 border rounded text-sm"></textarea>
					<div class="flex gap-3">
						<select bind:value={newType} aria-label={$_('assistantTestCases.caseType')} class="px-3 py-2 border rounded text-sm">
							<option value="single_turn">{$_('assistantTestCases.normal')}</option>
							<option value="multi_turn">{$_('assistantTestCases.multi')}</option>
							<option value="adversarial">{$_('assistantTestCases.adversarial')}</option>
						</select>
						<input bind:value={newExpected} aria-label={$_('assistantTestCases.expected')} placeholder={$_('assistantTestCases.expected')}
							class="flex-1 px-3 py-2 border rounded text-sm" />
					</div>
					<div class="flex gap-2">
						<button onclick={handleAddScenario}
							class="px-3 py-1.5 text-sm rounded bg-blue-600 text-white hover:bg-blue-700">
							{$_('assistantTestCases.saveCase')}
						</button>
						<button onclick={() => showAddForm = false}
							class="px-3 py-1.5 text-sm rounded bg-gray-200 hover:bg-gray-300">
							{$_('common.cancel')}
						</button>
					</div>
				</div>
			{/if}

			{#if scenarios.length === 0}
				<p class="text-gray-400 text-sm italic">{$_('assistantTestCases.empty')}</p>
			{:else}
				<div class="border rounded-lg overflow-hidden">
					<table class="w-full text-sm">
						<thead class="bg-gray-50">
							<tr>
								<th class="px-4 py-2 text-left text-gray-600 font-medium">{$_('assistantTestCases.caseTitle')}</th>
								<th class="px-4 py-2 text-left text-gray-600 font-medium">{$_('assistantTestCases.caseType')}</th>
								<th class="px-4 py-2 text-left text-gray-600 font-medium">{$_('assistantTestCases.caseMessage')}</th>
								{#if !readOnly}<th class="px-4 py-2 text-right text-gray-600 font-medium">{$_('assistantTestCases.actions')}</th>{/if}
							</tr>
						</thead>
						<tbody>
							{#each scenarios as s}
								<tr class="border-t hover:bg-gray-50">
									<td class="px-4 py-2 font-medium">{s.title}</td>
									<td class="px-4 py-2">
										<span class="px-2 py-0.5 rounded text-xs {(TYPE_BADGES[s.scenario_type] || TYPE_BADGES.single_turn).color}">{(TYPE_BADGES[s.scenario_type] || TYPE_BADGES.single_turn).label}</span>
									</td>
									<td class="px-4 py-2 text-gray-600 whitespace-pre-wrap break-words max-w-[300px]">
										{#each s.messages || [] as message}
											<div>{message.content}</div>
										{/each}
									</td>
									{#if !readOnly}
									<td class="px-4 py-2 text-right">
										<button onclick={() => handleRunSingle(s.id, false)}
											disabled={running}
											class="text-xs text-blue-600 hover:underline disabled:opacity-50 mr-2"
											title={$_('assistantTestCases.runTitle')}>▶ {$_('assistantTestCases.run')}</button>
										<button onclick={() => handleRunSingle(s.id, true)}
											disabled={running}
											class="text-xs text-purple-600 hover:underline disabled:opacity-50 mr-2"
											title={$_('assistantTestCases.debugTitle')}>🔍 {$_('assistantTestCases.debug')}</button>
										<button onclick={() => handleDeleteScenario(s.id)} aria-label={$_('assistantTestCases.delete') + ' ' + s.title}
											class="text-xs text-red-500 hover:underline">✕</button>
									</td>
									{/if}
								</tr>
							{/each}
						</tbody>
					</table>
				</div>

				{#if !readOnly}
				<div class="flex gap-2 mt-3">
					<button onclick={() => handleRunAll(false)}
						disabled={running || scenarios.length === 0}
						class="px-3 py-1.5 text-sm font-medium rounded-md bg-green-50 text-green-700 hover:bg-green-100 border border-green-200 disabled:opacity-50">
						{running ? '⏳ ' + $_('assistantTestCases.running') : '▶ ' + $_('assistantTestCases.runAll')}
					</button>
					<button onclick={() => handleRunAll(true)}
						disabled={running || scenarios.length === 0}
						class="px-3 py-1.5 text-sm font-medium rounded-md bg-purple-50 text-purple-700 hover:bg-purple-100 border border-purple-200 disabled:opacity-50">
						{running ? '⏳ ' + $_('assistantTestCases.running') : '🔍 ' + $_('assistantTestCases.debugAll')}
					</button>
					{#if !workspace}<button onclick={() => onLaunchSkill('test-and-evaluate')}
						class="px-3 py-1.5 text-sm font-medium rounded-md bg-emerald-50 text-emerald-700 hover:bg-emerald-100 border border-emerald-200">
						🤖 {$_('assistantTestCases.withAgent')}
					</button>{/if}
				</div>
				{/if}
			{/if}
		</div>

		<!-- Test Runs Section -->
		{#if runs.length > 0}
			<div>
				<h3 class="text-lg font-semibold text-gray-800 mb-3">
					{$_('assistantTestCases.runs')} ({runs.length})
				</h3>
				<div class="space-y-2">
					{#each runs as run}
						{@const evalResult = getEvalForRun(run.id)}
						<div class="border rounded-lg overflow-hidden">
							<div class="flex items-center justify-between px-4 py-2 bg-gray-50 cursor-pointer hover:bg-gray-100"
								role="button" tabindex="0"
								onclick={() => toggleRunDetail(run.id)}
								onkeydown={(e) => { if (e.key === 'Enter') toggleRunDetail(run.id); }}>
								<div class="flex items-center gap-3 text-sm">
									<span class="font-medium">{getScenarioTitle(run.scenario_id)}</span>
									<span class="text-gray-400">{run.model_used}</span>
									<span class="text-gray-400">{$_('assistantTestCases.tokens', {values:{count:run.token_usage?.total_tokens || 0}})}</span>
									<span class="text-gray-400">{Math.round(run.elapsed_ms || 0)}ms</span>
									{#if evalResult}
										{@const vb = VERDICT_BADGES[evalResult.verdict] || {}}
										<span class="px-2 py-0.5 rounded text-xs {vb.color}">{vb.label}</span>
                                        <span class="text-xs">{evalResult.evaluator === 'legatus' ? evaluationLabels.legatus : evaluationLabels.human}</span>
									{/if}
								</div>
								<div class="flex items-center gap-2">
									{#if !readOnly && !evalResult}
										<button onclick={(e) => { e.stopPropagation(); evaluatingRunId = run.id; }}
											class="text-xs text-blue-600 hover:underline">
											{$_('assistantTestCases.evaluate')}
										</button>
									{/if}
									<span class="text-gray-400 text-xs">{expandedRunId === run.id ? '▼' : '▶'}</span>
								</div>
							</div>

							{#if expandedRunId === run.id}
								<div class="px-4 py-3 text-sm border-t bg-white space-y-2">
									<div>
										<span class="font-medium text-gray-600">{$_('assistantTestCases.input')}:</span>
										<div class="mt-1 p-2 bg-blue-50 rounded text-gray-700 font-mono text-xs whitespace-pre-wrap">
											{run.input_messages?.map(m => `[${m.role}] ${m.content}`).join('\n') || ''}
										</div>
									</div>
									<div>
										<span class="font-medium text-gray-600">{$_('assistantTestCases.response')}:</span>
										<div class="mt-1 p-2 bg-green-50 rounded text-gray-700 text-xs whitespace-pre-wrap max-h-[300px] overflow-y-auto">
											{run.response || $_('assistantTestCases.noResponse')}
										</div>
									</div>
									{#if evalResult?.notes}
										<div class="text-xs text-gray-500">
											{$_('assistantTestCases.notes')}: {evalResult.notes}
										</div>
									{/if}
								</div>
							{/if}
						</div>
					{/each}
				</div>
			</div>
		{/if}

		<!-- Evaluation Modal -->
		{#if !readOnly && evaluatingRunId}
			<dialog open class="fixed inset-0 z-50 bg-transparent m-0 p-0 w-full h-full max-w-none max-h-none">
				<div class="fixed inset-0 bg-black/30 flex items-center justify-center">
					<form method="dialog" class="bg-white rounded-lg p-6 w-96 shadow-xl space-y-3"
						onsubmit={(e) => { e.preventDefault(); handleEvaluate(); }}>
						<h3 class="text-lg font-semibold">{$_('assistantTestCases.evaluationTitle')}</h3>
						<div class="flex gap-2">
							{#each ['good', 'bad', 'mixed'] as v}
								{@const vb = VERDICT_BADGES[v]}
								<button type="button"
									onclick={() => evalVerdict = v}
									class="flex-1 px-3 py-2 rounded border text-sm {evalVerdict === v ? 'ring-2 ring-blue-400' : ''} {vb.color}">
									{vb.label}
								</button>
							{/each}
						</div>
						<textarea bind:value={evalNotes} aria-label={$_('assistantTestCases.notes')} placeholder={$_('assistantTestCases.notesPlaceholder')}
							rows="2" class="w-full px-3 py-2 border rounded text-sm"></textarea>
						<div class="flex gap-2 justify-end">
							<button type="button" onclick={() => { evaluatingRunId = null; evalVerdict = ''; evalNotes = ''; }}
								class="px-3 py-1.5 text-sm rounded bg-gray-200 hover:bg-gray-300">{$_('common.cancel')}</button>
							<button type="submit" disabled={!evalVerdict}
								class="px-3 py-1.5 text-sm rounded bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50">
								{$_('assistantTestCases.submit')}
							</button>
						</div>
					</form>
				</div>
			</dialog>
		{/if}
	{/if}
</div>

<!-- Delete Scenario Confirmation Modal -->
<ConfirmationModal
    bind:isOpen={showDeleteScenarioModal}
    title={$_('assistantTestCases.delete')}
    message={$_('assistantTestCases.confirmDelete')}
    confirmText={$_('common.delete')}
    cancelText={$_('common.cancel')}
    variant="danger"
    onconfirm={confirmDeleteScenario}
    oncancel={() => { showDeleteScenarioModal = false; scenarioToDelete = null; }}
/>
