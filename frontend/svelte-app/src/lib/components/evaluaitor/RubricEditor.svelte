<script>
  import { workspace } from '$lib/session/team';
  import { onMount } from 'svelte';
  import { _, locale } from '$lib/i18n';
  import { goto } from '$app/navigation';
  import { base } from '$app/paths';
  import { page } from '$app/stores';
  import { rubricStore } from '$lib/stores/rubricStore.svelte.js';
  import {
    fetchRubric,
    createRubric,
    savedRubricId,
    updateRubric,
    editorRubric
  } from '$lib/services/rubricService';
  import RubricTable from './RubricTable.svelte';
  import RubricMetadataForm from './RubricMetadataForm.svelte';
  import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';

  // Props
  let { rubricId } = $props();

  // Local state
  let loading = $state(true);
  let saving = $state(false);
  /** @type {string | undefined} */
  let revision;
  /** @type {string|null} */
  let error = $state(null);
  /** @type {string|null} */
  let successMessage = $state(null);
  let showSaveAsModal = $state(false);
  let saveAsTitle = $state('');

  /** @type {AbortController | null} */
  let active = null;
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  let expiry;
  /** @type {ReturnType<typeof setTimeout> | undefined} */
  let dismiss;

  function begin() {
    active?.abort();
    clearTimeout(expiry);
    clearTimeout(dismiss);
    const request = new AbortController();
    active = request;
    expiry = setTimeout(() => request.abort(), 20000);
    return request;
  }

  // Check if we're in edit mode - default to false (view mode)
  let isEditMode = $state(false);
  
  // Discard changes confirmation modal
  let showDiscardModal = $state(false);

  // Check URL params for edit mode
  $effect(() => {
    const urlParams = new URLSearchParams($page.url.search);
    if (urlParams.has('edit')) {
      isEditMode = !workspace?.support && urlParams.get('edit') === 'true';
    }
  });

  // Enter edit mode
  function enterEditMode() {
    isEditMode = true;
  }

  // Open discard changes modal
  function cancelEdit() {
    showDiscardModal = true;
  }
  
  // Confirm discard changes
  function confirmDiscard() {
    loadRubric(); // Reload from backend to discard changes
    isEditMode = false;
    showDiscardModal = false;
  }
  
  // Cancel discard
  function cancelDiscard() {
    showDiscardModal = false;
  }

  // Load rubric data
  async function loadRubric() {
    rubricStore.reset();
    error = null;
    successMessage = null;
    if (!rubricId) {
      error = ($locale ? $_('rubrics.editor.missingId') : 'No rubric ID provided');
      loading = false;
      return;
    }

    const request = begin();
    loading = true;
    try {
      const row = await fetchRubric(rubricId, request.signal);
      if (request !== active) return;
      const data = editorRubric(row, rubricId);
      if (!data || request.signal.aborted) throw new Error('Invalid rubric response');
      revision = row.revision;
      rubricStore.loadRubric(data);
    } catch {
      if (request === active) error = $locale ? $_('rubrics.editor.loadError') : 'Failed to load rubric';
    } finally {
      if (request === active) {
        clearTimeout(expiry);
        active = null;
        loading = false;
      }
    }
  }

  async function saveRubric() {
    if (loading || saving || showSaveAsModal) return;
    const rubricData = rubricStore.getRubricData();
    if (!rubricData) {
      error = ($locale ? $_('rubrics.editor.empty') : 'No rubric data to save');
      return;
    }

    // Validate rubric
    const validation = rubricStore.validate((key, fallback, values) => $locale ? $_('rubrics.editor.' + key, {values, default: fallback}) : fallback);
    if (!validation.isValid) {
      error = `${$locale ? $_('rubrics.editor.validation') : 'Validation errors'}: ${validation.errors.join(', ')}`;
      return;
    }

    const request = begin();
    try {
      saving = true;
      error = null;
      successMessage = null;

      // Prepare full rubric data for API
      const fullRubricData = {
        ...rubricData,
        revision,
        rubricId: rubricId,
        metadata: {
          ...rubricData.metadata,
          modifiedAt: new Date().toISOString()
        }
      };

      const row = await updateRubric(rubricId, fullRubricData, request.signal);
      if (request !== active) return;
      const saved = editorRubric(row, rubricId);
      if (!saved || request.signal.aborted) throw new Error('Missing update confirmation');

      // This is the committed row. Another GET can fail, or return a later edit.
      revision = row.revision;
      rubricStore.loadRubric(saved);
      isEditMode = false;
      successMessage = $locale ? $_('rubrics.editor.updated') : 'Rubric updated';
      dismiss = setTimeout(() => { successMessage = null; }, 3000);
    } catch (reason) {
      if (request !== active) return;
      if (reason instanceof Error && 'status' in reason && reason.status === 409) {
        error = $locale ? $_('rubrics.editor.saveConflict')
          : 'Another edit was saved. Your changes are still here. Save a copy or reopen the latest version.';
        return;
      }
      error = $locale ? $_('rubrics.editor.updateUnconfirmed')
        : 'Update unconfirmed. Your edits are still here. Check the saved rubric before trying again.';
    } finally {
      if (request === active) {
        clearTimeout(expiry);
        active = null;
        saving = false;
      }
    }
  }

  // Save as new version
  async function saveAsNewVersion() {
    const rubricData = rubricStore.getRubricData();
    if (!rubricData) {
      error = ($locale ? $_('rubrics.editor.empty') : 'No rubric data to save');
      return;
    }

    // Validate rubric
    const validation = rubricStore.validate((key, fallback, values) => $locale ? $_('rubrics.editor.' + key, {values, default: fallback}) : fallback);
    if (!validation.isValid) {
      error = `${$locale ? $_('rubrics.editor.validation') : 'Validation errors'}: ${validation.errors.join(', ')}`;
      return;
    }

    // Show modal to ask for new title
    saveAsTitle = `${rubricData.title} (${$locale ? $_('rubrics.editor.copy') : 'Copy'})`;
    error = null;
    showSaveAsModal = true;
  }

  // Confirm save as with the new title
  async function confirmSaveAs() {
    if (saving || loading || !showSaveAsModal) return;
    if (!saveAsTitle.trim()) {
      error = ($locale ? $_('rubrics.editor.titleNeeded') : 'Please enter a title for the new rubric');
      return;
    }

    const rubricData = rubricStore.getRubricData();
    if (!rubricData) {
      error = ($locale ? $_('rubrics.editor.empty') : 'No rubric data to save');
      return;
    }

    const request = begin();
    try {
      saving = true;
      error = null;
      successMessage = null;

      // Create new rubric with the specified title
      const versionedData = {
        ...rubricData,
        title: saveAsTitle,
        metadata: {
          ...rubricData.metadata,
          createdAt: new Date().toISOString(),
          modifiedAt: new Date().toISOString()
        }
      };

      const response = await createRubric(versionedData, request.signal);
      if (request !== active) return;
      const id = savedRubricId(response);
      if (typeof id !== 'string' || !id.trim() || id === rubricId || request.signal.aborted) {
        throw new Error('Missing version confirmation');
      }
      showSaveAsModal = false;
      saveAsTitle = '';
      successMessage = $locale ? $_('rubrics.editor.versionSaved') : 'Rubric saved as new version';
      window.location.assign(base + '/evaluaitor/' + encodeURIComponent(id));
    } catch {
      if (request === active) error = $locale ? $_('rubrics.editor.copyUnconfirmed')
        : 'LAMB could not confirm the save. Try again. It will not create a second copy.';
    } finally {
      if (request === active) {
        clearTimeout(expiry);
        active = null;
        saving = false;
      }
    }
  }

  // Cancel save as
  function cancelSaveAs() {
    if (saving) return;
    showSaveAsModal = false;
    saveAsTitle = '';
    error = null;
  }

  // Handle undo/redo
  function handleUndo() {
    rubricStore.undo();
    error = null;
  }

  function handleRedo() {
    rubricStore.redo();
    error = null;
  }

  // Handle back navigation
  function handleBack() {
    goto(base + '/evaluaitor');
  }

  // Initialize
  onMount(() => {
    loadRubric();
    return () => {
      active?.abort();
      active = null;
      clearTimeout(expiry);
      clearTimeout(dismiss);
    };
  });

  let section = $derived($locale ? $_('rubrics.title') : 'Rubrics');
</script>

<svelte:head>
  <title>{!loading && !error && rubricStore.rubric?.title ? rubricStore.rubric.title + ' - ' : ''}{section} - LAMB</title>
</svelte:head>

{#if !loading && !error && rubricStore.rubric}
<span hidden data-aac-resource="rubric" data-aac-id={rubricId} data-aac-tab="view"></span>
{/if}

<div class="min-h-screen bg-gray-50">
  <!-- Success Toast -->
  {#if successMessage}
    <div class="fixed top-4 right-4 z-50 animate-fade-in">
      <div class="bg-green-50 border border-green-200 rounded-md p-4 shadow-lg">
        <div class="flex items-center">
          <div class="flex-shrink-0">
            <svg class="h-5 w-5 text-green-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"/>
            </svg>
          </div>
          <div class="ml-3">
            <p class="text-sm font-medium text-green-800">{successMessage}</p>
          </div>
          <div class="ml-auto pl-3">
            <button
              onclick={() => successMessage = null}
              class="inline-flex text-green-400 hover:text-green-600"
              aria-label={($locale ? $_('rubrics.editor.dismiss') : 'Dismiss success message')}
            >
              <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
              </svg>
            </button>
          </div>
        </div>
      </div>
    </div>
  {/if}

  <!-- Save As Modal -->
  {#if showSaveAsModal}
    <div class="fixed inset-0 z-50 overflow-y-auto">
      <div class="flex items-center justify-center min-h-screen px-4 pt-4 pb-20 text-center sm:block sm:p-0">
        <!-- Background overlay -->
        <div
          class="fixed inset-0 transition-opacity bg-gray-500 bg-opacity-75"
          onclick={cancelSaveAs}
          onkeydown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              cancelSaveAs();
            }
          }}
          role="button"
          aria-label={($locale ? $_('rubrics.editor.close') : 'Close modal')}
          tabindex="-1"
        ></div>

        <!-- Modal panel -->
        <div class="relative z-50 inline-block align-bottom bg-white rounded-lg px-4 pt-5 pb-4 text-left overflow-hidden shadow-xl transform transition-all sm:my-8 sm:align-middle sm:max-w-lg sm:w-full sm:p-6">
          <div>
            <div class="mt-3 text-center sm:mt-0 sm:text-left">
              <h3 class="text-lg leading-6 font-medium text-gray-900">
                {($locale ? $_('rubrics.editor.saveAs') : 'Save as New Rubric')}
              </h3>
              <div class="mt-4">
                <label for="rubric-title" class="block text-sm font-medium text-gray-700">
                  {($locale ? $_('rubrics.editor.rubricTitle') : 'Rubric Title')}
                </label>
                <input
                  id="rubric-title"
                  type="text"
                  bind:value={saveAsTitle}
                  disabled={saving}
                  class="mt-1 block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 focus:outline-none focus:ring-blue-500 focus:border-blue-500 sm:text-sm"
                  placeholder={($locale ? $_('rubrics.editor.newTitle') : 'Enter new rubric title')}
                  onkeydown={(e) => {
                    if (e.key === 'Enter') {
                      confirmSaveAs();
                    } else if (e.key === 'Escape') {
                      cancelSaveAs();
                    }
                  }}
                />
                <p class="mt-2 text-sm text-gray-500">
                  {($locale ? $_('rubrics.editor.saveAsHint') : 'A new rubric will be created with this title.')}
                </p>
                {#if error}<p role="alert" class="mt-2 text-sm text-red-700">{error}</p>{/if}
              </div>
            </div>
          </div>
          <div class="mt-5 sm:mt-4 sm:flex sm:flex-row-reverse">
            <button
              type="button"
              onclick={confirmSaveAs}
              disabled={saving || !saveAsTitle.trim()}
              class="w-full inline-flex justify-center rounded-md border border-transparent shadow-sm px-4 py-2 bg-blue-600 text-base font-medium text-white hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 sm:ml-3 sm:w-auto sm:text-sm disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {#if saving}
                <svg class="animate-spin -ml-1 mr-2 h-4 w-4 text-white" fill="none" viewBox="0 0 24 24">
                  <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                  <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                </svg>
                {($locale ? $_('rubrics.editor.creating') : 'Creating...')}
              {:else}
                {($locale ? $_('rubrics.createRubric') : 'Create Rubric')}
              {/if}
            </button>
            <button
              type="button"
              onclick={cancelSaveAs}
              disabled={saving}
              class="mt-3 w-full inline-flex justify-center rounded-md border border-gray-300 shadow-sm px-4 py-2 bg-white text-base font-medium text-gray-700 hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 sm:mt-0 sm:w-auto sm:text-sm disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {($locale ? $_('rubrics.editor.cancel') : 'Cancel')}
            </button>
          </div>
        </div>
      </div>
    </div>
  {/if}

  <!-- Header -->
  <div class="bg-white shadow">
    <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
      <div class="py-6">
        <!-- Back button and status indicator -->
        <div class="flex items-center justify-between mb-4">
          <button
            onclick={handleBack}
            class="p-2 rounded-md text-gray-400 hover:text-gray-500 hover:bg-gray-100"
            aria-label={($locale ? $_('rubrics.editor.back') : 'Go back')}
          >
            <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7"/>
            </svg>
          </button>

          <!-- Status Badge and Action Buttons -->
          {#if !loading && rubricStore.rubric}
          <div class="flex items-center space-x-3">
            {#if isEditMode}
              <!-- Edit Mode Indicator -->
              <span class="inline-flex items-center px-3 py-1 rounded-md text-sm font-medium bg-blue-100 text-blue-800 border border-blue-200">
                <svg class="-ml-0.5 mr-2 h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z"/>
                </svg>
                {($locale ? $_('rubrics.editor.editing') : 'Editing Rubric')}
              </span>
              
              <!-- Undo/Redo buttons -->
              <button
                onclick={handleUndo}
                disabled={saving || !rubricStore.canUndo}
                class="p-2 rounded-md text-gray-400 hover:text-gray-500 hover:bg-gray-100 disabled:opacity-50 disabled:cursor-not-allowed"
                title={($locale ? $_('rubrics.editor.undo') : 'Undo')}
              >
                <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M3 10h10a8 8 0 018 8v2M3 10l6 6m-6-6l6-6"/>
                </svg>
              </button>
              <button
                onclick={handleRedo}
                disabled={saving || !rubricStore.canRedo}
                class="p-2 rounded-md text-gray-400 hover:text-gray-500 hover:bg-gray-100 disabled:opacity-50 disabled:cursor-not-allowed"
                title={($locale ? $_('rubrics.editor.redo') : 'Redo')}
              >
                <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 10H11a8 8 0 00-8 8v2M21 10l-6 6m6-6l-6-6"/>
                </svg>
              </button>

              <!-- Cancel Edit Button -->
              <button
                onclick={cancelEdit}
                disabled={saving || loading}
                class="inline-flex items-center px-4 py-2 border border-gray-300 shadow-sm text-sm font-medium rounded-md text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                <svg class="-ml-1 mr-2 h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
                </svg>
                {($locale ? $_('rubrics.editor.cancel') : 'Cancel')}
              </button>

              <!-- Update/Save Button -->
              <button
                onclick={saveRubric}
                disabled={saving || loading}
                class="inline-flex items-center px-4 py-2 border border-transparent text-sm font-medium rounded-md shadow-sm text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {#if saving}
                  <svg class="animate-spin -ml-1 mr-2 h-4 w-4 text-white" fill="none" viewBox="0 0 24 24">
                    <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                    <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path>
                  </svg>
                  {$locale ? $_('rubrics.editor.updating') : 'Updating...'}
                {:else}
                  <svg class="-ml-1 mr-2 h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7"/>
                  </svg>
                  {$locale ? $_('rubrics.editor.update') : 'Update Rubric'}
                {/if}
              </button>

              <!-- Save as New Version -->
              <button
                onclick={saveAsNewVersion}
                disabled={saving || loading}
                class="inline-flex items-center px-4 py-2 border border-gray-300 shadow-sm text-sm leading-4 font-medium rounded-md text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {($locale ? $_('rubrics.editor.newVersion') : 'Save as New Version')}
              </button>
            {:else}
              <!-- VIEW MODE: Show view label and edit button -->
              
              <!-- View Only Label/Badge -->
              <span class="inline-flex items-center px-3 py-1 rounded-md text-sm font-medium bg-gray-100 text-gray-700 border border-gray-300">
                <svg class="-ml-0.5 mr-2 h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"/>
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z"/>
                </svg>
                {($locale ? $_('rubrics.editor.readOnly') : 'View Only')}
              </span>

              <!-- Edit Button -->
              {#if !workspace?.support}<button
                onclick={enterEditMode}
                class="inline-flex items-center px-4 py-2 border border-transparent text-sm font-medium rounded-md shadow-sm text-white bg-blue-600 hover:bg-blue-700"
              >
                <svg class="-ml-1 mr-2 h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M11 5H6a2 2 0 00-2 2v11a2 2 0 002 2h11a2 2 0 002-2v-5m-1.414-9.414a2 2 0 112.828 2.828L11.828 15H9v-2.828l8.586-8.586z"/>
                </svg>
                {($locale ? $_('rubrics.editor.edit') : 'Edit')}
              </button>{/if}
            {/if}
          </div>
          {/if}
        </div>

        <!-- Rubric Title (Bigger) -->
        <h1 class="text-3xl font-bold text-gray-900 mb-3">
          {rubricStore.rubric?.title || ($locale ? $_('rubrics.editor.loading') : 'Loading...')}
        </h1>

        <!-- Description (Wide box below title) -->
        {#if rubricStore.rubric?.description}
        <div class="bg-gray-50 border border-gray-200 rounded-md p-4">
          <p class="text-sm text-gray-700 leading-relaxed">
            {rubricStore.rubric.description}
          </p>
        </div>
        {/if}
      </div>
    </div>
  </div>

  <!-- Main Content -->
  <div class="max-w-none mx-auto py-6 px-6 lg:px-12">
    {#if loading}
      <div class="text-center py-12">
        <div class="animate-spin rounded-full h-12 w-12 border-b-2 border-blue-600 mx-auto"></div>
        <p class="mt-4 text-lg text-gray-600">{($locale ? $_('rubrics.editor.loadingRubric') : 'Loading rubric...')}</p>
      </div>
    {:else if error && !showSaveAsModal}
      <div role="alert" class="bg-red-50 border border-red-200 rounded-md p-4 mb-6">
        <div class="flex">
          <div class="flex-shrink-0">
            <svg class="h-5 w-5 text-red-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-2.5L13.732 4c-.77-.833-1.964-.833-2.732 0L4.082 16.5c-.77.833.192 2.5 1.732 2.5z"/>
            </svg>
          </div>
          <div class="ml-3">
            <h3 class="text-sm font-medium text-red-800">{($locale ? $_('rubrics.editor.error') : 'Error')}</h3>
            <div class="mt-2 text-sm text-red-700">{error}</div>
            {#if !rubricStore.rubric}
            <div class="mt-4">
              <button
                onclick={loadRubric}
                type="button"
                class="mr-3 rounded bg-white px-3 py-1 text-red-800"
              >
                {$locale ? $_('rubrics.editor.retryLoad') : 'Try again'}
              </button>
              <button
                onclick={() => goto(base + '/evaluaitor')}
                class="bg-red-100 px-3 py-2 rounded-md text-sm font-medium text-red-800 hover:bg-red-200"
              >
                {($locale ? $_('rubrics.editor.backToList') : 'Back to Rubrics')}
              </button>
            </div>
            {/if}
          </div>
        </div>
      </div>
    {/if}
    {#if !loading && rubricStore.rubric}
      <div class="space-y-8" inert={saving || showSaveAsModal} aria-busy={saving}>
        <RubricMetadataForm {isEditMode} />
        <RubricTable {isEditMode} />
      </div>
    {/if}
  </div>
</div>

<!-- Discard Changes Confirmation Modal -->
<ConfirmationModal
    bind:isOpen={showDiscardModal}
    title={($locale ? $_('rubrics.editor.discardTitle') : 'Discard Changes')}
    message={($locale ? $_('rubrics.editor.discardHint') : 'Discard unsaved changes and leave the editor?')}
    confirmText={($locale ? $_('rubrics.editor.discard') : 'Discard')}
    variant="warning"
    onconfirm={confirmDiscard}
    oncancel={cancelDiscard}
/>

<style>
  /* Toast animation */
  @keyframes fade-in {
    from {
      opacity: 0;
      transform: translateY(-1rem);
    }
    to {
      opacity: 1;
      transform: translateY(0);
    }
  }
  
  .animate-fade-in {
    animation: fade-in 0.3s ease-out;
  }
</style>
