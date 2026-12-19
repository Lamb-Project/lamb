<script>
	import { onMount } from 'svelte';
	import { _ } from 'svelte-i18n';
	import { byName, readEditor, saveShares } from '$lib/services/assistantSharing.js';

	/** @typedef {import('$lib/services/assistantSharing.js').Recipient} Recipient */
	/** @typedef {import('$lib/services/assistantSharing.js').Grant} Grant */
	/** @type {{assistant: {id: number|string}, token: string|null, onClose: () => void, onSaved: (grants: Grant[]) => void, onRead?: (grants: Grant[]) => void}} */
	let { assistant, token, onClose, onSaved, onRead } = $props();

	/** @type {Recipient[]} */
	let sharedUsers = $state([]);
	/** @type {Recipient[]} */
	let availableUsers = $state([]);
	/** @type {number[]} */
	let expected = $state([]);
	/** @type {string[]} */
	let selectedShared = $state([]);
	/** @type {string[]} */
	let selectedAvailable = $state([]);
	let loading = $state(true);
	let saving = $state(false);
	let loadError = $state('');
	let saveError = $state('');
	let searchShared = $state('');
	let searchAvailable = $state('');
	/** @type {AbortController | null} */
	let current = null;

	/** @param {Recipient} user @param {string} query */
	function matches(user, query) {
		return (user.name + ' ' + user.email).toLowerCase().includes(query.toLowerCase());
	}
	let filteredShared = $derived(sharedUsers.filter(user => matches(user, searchShared)));
	let filteredAvailable = $derived(availableUsers.filter(user => matches(user, searchAvailable)));
	let canMoveLeft = $derived(selectedShared.length > 0);
	let canMoveRight = $derived(selectedAvailable.length > 0);
	let canMoveAllLeft = $derived(sharedUsers.length > 0);
	let canMoveAllRight = $derived(availableUsers.length > 0);

	onMount(() => {
		void loadData();
		return () => {
			current?.abort();
			current = null;
		};
	});

	function close() {
		if (!saving) onClose();
	}

	async function loadData() {
		if (current) return;
		if (!token) {
			loadError = 'forbidden';
			loading = false;
			return;
		}
		loading = true;
		loadError = '';
		saveError = '';
		const run = current = new AbortController();
		const timeout = setTimeout(() => run.abort(), 20000);
		try {
			const data = await readEditor(assistant.id, token, run.signal);
			if (current !== run) return;
			sharedUsers = data.shared;
			availableUsers = data.available;
			expected = data.expected;
			onRead?.(data.current);
			selectedShared = [];
			selectedAvailable = [];
			searchShared = '';
			searchAvailable = '';
		} catch (error) {
			if (current === run) loadError = error instanceof Error && error.message === 'forbidden' ? 'forbidden' : 'loadFailed';
		} finally {
			clearTimeout(timeout);
			run.abort(); // Cancel the sibling request when only one read failed.
			if (current === run) {
				current = null;
				loading = false;
			}
		}
	}

	// Move selected available users to shared (using email as identifier)
	function moveToShared() {
		if (selectedAvailable.length === 0) return;
		
		const toMove = availableUsers.filter(u => selectedAvailable.includes(u.email));
		availableUsers = availableUsers.filter(u => !selectedAvailable.includes(u.email));
		sharedUsers = [...sharedUsers, ...toMove].sort(byName);
		selectedAvailable = [];
	}

	// Move selected shared users to available (using email as identifier)
	function moveToAvailable() {
		if (selectedShared.length === 0) return;
		
		const toMove = sharedUsers.filter(u => selectedShared.includes(u.email));
		sharedUsers = sharedUsers.filter(u => !selectedShared.includes(u.email));
		availableUsers = [...availableUsers, ...toMove].sort(byName);
		selectedShared = [];
	}

	// Move ALL available to shared
	function moveAllToShared() {
		sharedUsers = [...sharedUsers, ...availableUsers].sort(byName);
		availableUsers = [];
		selectedAvailable = [];
	}

	// Move ALL shared to available
	function moveAllToAvailable() {
		availableUsers = [...availableUsers, ...sharedUsers].sort(byName);
		sharedUsers = [];
		selectedShared = [];
	}

	async function saveChanges() {
		if (!token || current || loading || loadError || saveError === 'conflict') return;
		saving = true;
		saveError = '';
		const run = current = new AbortController();
		const timeout = setTimeout(() => run.abort(), 20000);
		try {
			const saved = await saveShares(assistant.id, token, run.signal, sharedUsers, expected);
			if (current !== run) return;
			onSaved(saved);
			onClose();
		} catch (error) {
			if (current !== run) return;
			const reason = error instanceof Error ? error.message : '';
			saveError = ['conflict', 'forbidden'].includes(reason) ? reason : 'saveFailed';
		} finally {
			clearTimeout(timeout);
			if (current === run) {
				current = null;
				saving = false;
			}
		}
	}

	// Toggle checkbox selection (using email as identifier)
	/** @param {string} userEmail */
	function toggleShared(userEmail) {
		if (selectedShared.includes(userEmail)) {
			selectedShared = selectedShared.filter(email => email !== userEmail);
		} else {
			selectedShared = [...selectedShared, userEmail];
		}

	}

	/** @param {string} userEmail */
	function toggleAvailable(userEmail) {
		if (selectedAvailable.includes(userEmail)) {
			selectedAvailable = selectedAvailable.filter(email => email !== userEmail);
		} else {
			selectedAvailable = [...selectedAvailable, userEmail];
		}

	}
</script>

<!-- Modal Overlay -->
<div 
	class="modal-overlay" 
	role="button" 
	tabindex="0"
	onclick={close}
	onkeydown={(e) => e.key === 'Escape' && close()}
>
	<div 
		class="modal-container" 
		role="dialog"
		aria-modal="true"
		tabindex="-1"
		onclick={(e) => e.stopPropagation()}
		onkeydown={(e) => { if (e.key === 'Escape') close(); e.stopPropagation(); }}
		aria-labelledby="sharing-title"
		aria-describedby="sharing-scope"
	>
		<div class="modal-header">
			<h2 id="sharing-title">{$_('assistants.sharing.manageButton')}</h2>
			<button class="close-btn" onclick={close} disabled={saving} aria-label={$_('assistants.sharing.close')}>×</button>
		</div>


		<div id="sharing-scope" class="sharing-notice">
			<strong>{$_('sharedActivity.scope')}</strong>
			<p>{$_('sharedActivity.grant')}</p>
			<p>{$_('sharedActivity.privacy')}</p>
		</div>

		{#if loading}
			<div class="loading" role="status">{$_('assistants.sharing.loading')}</div>
		{:else if loadError}
			<div class="error-message" role="alert">
				{$_('assistants.sharing.' + loadError)}
				<button type="button" class="btn-cancel" onclick={loadData}>{$_('assistants.sharing.retry')}</button>
			</div>
		{:else}
			{#if saveError}
				<div class="error-message" role="alert">
					{$_('assistants.sharing.' + saveError)}
					<button type="button" class="btn-cancel" onclick={loadData}>{$_('assistants.sharing.reload')}</button>
				</div>
			{/if}
			<div class="modal-body" inert={saving || saveError === 'conflict'}>
				<!-- Left Panel: Shared Users -->
				<div class="user-panel">
					<h3>{$_('assistants.sharing.shared')} ({sharedUsers.length})</h3>
					<input
						type="text"
						placeholder={$_('assistants.sharing.searchShared')}
						bind:value={searchShared}
						class="search-input"
					/>
					<div class="user-list">
						{#each filteredShared as user (user.email)}
							<label class="user-item">
								<input
									type="checkbox"
									checked={selectedShared.includes(user.email)}
									onchange={() => toggleShared(user.email)}
								/>
								<div class="user-info">
									<div class="user-name">{user.name}</div>
									<div class="user-email">{user.email}</div>
								</div>
							</label>
						{/each}
					</div>
				</div>

				<!-- Middle: Move Buttons (Top to Bottom: <<, <, >, >>) -->
			<div class="move-buttons">
				<button
					class="move-btn move-all-left"
					onclick={moveAllToShared}
					disabled={!canMoveAllRight}
					title={$_('assistants.sharing.grantAll')}
				>
					≪
				</button>
				<button
					class="move-btn move-left"
					onclick={moveToShared}
					disabled={!canMoveRight}
					title={$_('assistants.sharing.grant')}
				>
					‹
				</button>
				<button
					class="move-btn move-right"
					onclick={moveToAvailable}
					disabled={!canMoveLeft}
					title={$_('assistants.sharing.remove')}
				>
					›
				</button>
				<button
					class="move-btn move-all-right"
					onclick={moveAllToAvailable}
					disabled={!canMoveAllLeft}
					title={$_('assistants.sharing.removeAll')}
				>
					≫
				</button>
			</div>

				<!-- Right Panel: Available Users -->
				<div class="user-panel">
					<h3>{$_('assistants.sharing.available')} ({availableUsers.length})</h3>
					<input
						type="text"
						placeholder={$_('assistants.sharing.searchAvailable')}
						bind:value={searchAvailable}
						class="search-input"
					/>
					<div class="user-list">
						{#each filteredAvailable as user (user.email)}
							<label class="user-item">
								<input
									type="checkbox"
									checked={selectedAvailable.includes(user.email)}
									onchange={() => toggleAvailable(user.email)}
								/>
								<div class="user-info">
									<div class="user-name">{user.name}</div>
									<div class="user-email">{user.email}</div>
								</div>
							</label>
						{/each}
					</div>
				</div>
			</div>

			<!-- Footer: Action Buttons -->
			<div class="modal-footer">
				
				<div class="action-buttons">
					<button class="btn-cancel" onclick={close} disabled={saving}>
						{$_('assistants.sharing.cancel')}
					</button>
					<button 
						class="btn-save" 
						onclick={saveChanges}
						disabled={saving || saveError === 'conflict'}
					>
						{$_(saving ? 'assistants.sharing.saving' : 'assistants.sharing.save')}
					</button>
				</div>
			</div>
		{/if}
	</div>
</div>

<style>
	.modal-overlay {
		position: fixed;
		top: 0;
		left: 0;
		right: 0;
		bottom: 0;
		background: rgba(0, 0, 0, 0.5);
		display: flex;
		align-items: center;
		justify-content: center;
		z-index: 1000;
	}

	.modal-container {
		background: white;
		border-radius: 8px;
		width: 90%;
		max-width: 1000px;
		max-height: 80vh;
		display: flex;
		flex-direction: column;
		box-shadow: 0 4px 6px rgba(0, 0, 0, 0.1);
	}

	.modal-header {
		display: flex;
		justify-content: space-between;
		align-items: center;
		padding: 1.5rem;
		border-bottom: 1px solid #e5e7eb;
	}

	.modal-header h2 {
		margin: 0;
		font-size: 1.5rem;
		font-weight: 600;
	}

	.close-btn {
		background: none;
		border: none;
		font-size: 2rem;
		cursor: pointer;
		color: #6b7280;
		line-height: 1;
		padding: 0;
		width: 2rem;
		height: 2rem;
	}

	.close-btn:hover {
		color: #374151;
	}

	.sharing-notice {
		background: #eff6ff;
		color: #1e3a8a;
		padding: 1rem 1.5rem;
		line-height: 1.45;
		font-size: 0.9rem;
		max-height: 30vh;
		overflow: auto;
		flex-shrink: 0;
	}

	.sharing-notice p { margin: 0.25rem 0 0; }

	.modal-body {
		display: grid;
		grid-template-columns: 1fr auto 1fr;
		gap: 1.5rem;
		padding: 1.5rem;
		overflow: auto;
		flex: 1;
	}

	.user-panel {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}

	.user-panel h3 {
		margin: 0;
		font-size: 1.125rem;
		font-weight: 600;
		color: #374151;
	}

	.search-input {
		padding: 0.5rem;
		border: 1px solid #d1d5db;
		border-radius: 4px;
		font-size: 0.875rem;
	}

	.user-list {
		border: 1px solid #d1d5db;
		border-radius: 4px;
		overflow-y: auto;
		flex: 1;
		min-height: 300px;
		max-height: 400px;
	}

	.user-item {
		display: flex;
		align-items: flex-start;
		gap: 0.75rem;
		padding: 0.75rem;
		border-bottom: 1px solid #f3f4f6;
		cursor: pointer;
		transition: background 0.15s;
	}

	.user-item:hover {
		background: #f9fafb;
	}

	.user-item:last-child {
		border-bottom: none;
	}

	.user-item input[type="checkbox"] {
		margin-top: 0.25rem;
		cursor: pointer;
	}

	.user-info {
		flex: 1;
		min-width: 0;
	}

	.user-name {
		font-weight: 500;
		color: #111827;
		margin-bottom: 0.25rem;
	}

	.user-email {
		font-size: 0.875rem;
		color: #6b7280;
		word-break: break-all;
	}

	.move-buttons {
		display: flex;
		flex-direction: column;
		justify-content: center;
		gap: 0.5rem;
		padding-top: 2.5rem;
	}

	.move-btn {
		width: 2.5rem;
		height: 2.5rem;
		border: 1px solid #d1d5db;
		background: white;
		border-radius: 4px;
		cursor: pointer;
		font-size: 1.25rem;
		font-weight: bold;
		transition: all 0.15s;
		color: #374151;
	}

	.move-btn:hover:not(:disabled) {
		background: #f3f4f6;
		border-color: #9ca3af;
	}

	.move-btn:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	/* Color coding like Ollama modal */
	.move-all-right {
		background: #dc2626;
		color: white;
		border-color: #dc2626;
	}

	.move-all-right:hover:not(:disabled) {
		background: #b91c1c;
	}

	.move-right {
		background: #ef4444;
		color: white;
		border-color: #ef4444;
	}

	.move-right:hover:not(:disabled) {
		background: #dc2626;
	}

	.move-left {
		background: #93c5fd;
		color: white;
		border-color: #93c5fd;
	}

	.move-left:hover:not(:disabled) {
		background: #60a5fa;
	}

	.move-all-left {
		background: #3b82f6;
		color: white;
		border-color: #3b82f6;
	}

	.move-all-left:hover:not(:disabled) {
		background: #2563eb;
	}

	.modal-footer {
		padding: 1.5rem;
		border-top: 1px solid #e5e7eb;
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}

	.action-buttons {
		display: flex;
		justify-content: flex-end;
		gap: 0.75rem;
	}

	.btn-cancel, .btn-save {
		padding: 0.5rem 1.5rem;
		border-radius: 4px;
		font-weight: 500;
		cursor: pointer;
		transition: all 0.15s;
	}

	.btn-cancel {
		background: white;
		border: 1px solid #d1d5db;
		color: #374151;
	}

	.btn-cancel:hover:not(:disabled) {
		background: #f9fafb;
	}

	.btn-save {
		background: #3b82f6;
		border: 1px solid #3b82f6;
		color: white;
	}

	.btn-save:hover:not(:disabled) {
		background: #2563eb;
	}

	.btn-cancel:disabled, .btn-save:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}

	.loading {
		padding: 2rem;
		text-align: center;
		color: #6b7280;
	}

	.error-message {
		padding: 1rem;
		background: #fef2f2;
		border: 1px solid #fecaca;
		border-radius: 4px;
		color: #dc2626;
	}

	.user-panel { min-width: 0; }
	.error-message { overflow-wrap: anywhere; }
	.error-message button { margin: 0.25rem; }
	@media (max-width: 660px) {
		.modal-container { max-height: 94dvh; overflow-y: auto; }
		.modal-body { display: flex; flex-direction: column; padding: 0.75rem; gap: 0.5rem; }
		.modal-header, .modal-footer { padding: 0.5rem; }
		.user-list { min-height: 5rem; max-height: 8rem; }
		.user-panel { flex: 0 0 auto; gap: 0.25rem; }
		.move-buttons { flex-direction: row; padding-top: 0; }
		.move-btn { transform: rotate(90deg); }
	}
</style>

