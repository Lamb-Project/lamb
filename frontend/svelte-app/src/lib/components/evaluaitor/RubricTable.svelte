<script>
  import { _, locale } from '$lib/i18n';
  import { rubricStore, rubricColumns } from '$lib/stores/rubricStore.svelte.js';
  import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';

  // Props
  let { isEditMode = false } = $props();

  // Local state for inline editing
  /**
   * @typedef {import('$lib/stores/rubricStore.svelte.js').Criterion} Criterion
   * @typedef {import('$lib/stores/rubricStore.svelte.js').Level} Level
   * @typedef {import('$lib/stores/rubricStore.svelte.js').LevelColumn} LevelColumn
   * @typedef {'name'|'weight'|'description'} CellField
   */
  /** @type {{criterionId: string, levelId: string | null, columnKey?: string, field: CellField} | null} */
  let editingCell = $state(null);
  let editValue = $state('');
  const columns = $derived(rubricColumns(rubricStore.rubric?.criteria ?? []));
  
  // Delete confirmation modal state
  let showDeleteCriterionModal = $state(false);
  /** @type {string|null} */
  let criterionToDelete = $state(null);
  
  let showDeleteLevelModal = $state(false);
  /** @type {string|null} */
  let levelToDelete = $state(null);

  // Start editing a cell
  /**
   * @param {string} criterionId
   * @param {string | null} levelId
   * @param {CellField} field
   * @param {string} currentValue
   */
  function startEditing(criterionId, levelId, field, currentValue) {
    editingCell = { criterionId, levelId, field };
    editValue = currentValue || '';
  }

  /**
   * A missing cell is only inserted when the instructor commits an edit.
   * @param {Criterion} criterion
   * @param {LevelColumn} column
   * @param {Level | undefined} level
   */
  function startEditingLevel(criterion, column, level) {
    if (!isEditMode) return;
    editingCell = { criterionId: criterion.id, levelId: level?.id ?? null, columnKey: column.key, field: 'description' };
    editValue = level?.description ?? '';
  }

  /** @param {HTMLInputElement | HTMLTextAreaElement} node */
  function focusInput(node) {
    queueMicrotask(() => {
      if (!node.isConnected) return;
      node.focus();
      node.select();
    });
  }

  // Save cell edit
  function saveCellEdit() {
    if (!editingCell) return;
    const { criterionId, levelId, field, columnKey } = editingCell;
    // Clear first so a blur during DOM replacement cannot save the same edit again.
    editingCell = null;
    if (columnKey) {
      const column = columns.find(item => item.key === columnKey);
      if (levelId) {
        rubricStore.updateCell(criterionId, levelId, 'description', editValue);
      } else if (column && editValue.trim()) {
        rubricStore.addLevelToCriterion(criterionId, {
          score: column.score, label: column.label, description: editValue
        });
      }
    } else {
      // Editing criterion fields (name, description, weight)
      if (field === 'name' || field === 'description') {
        rubricStore.updateCriterion(criterionId, { [field]: editValue });
      } else if (field === 'weight') {
        const weight = parseFloat(editValue);
        if (!isNaN(weight) && weight >= 0) {
          rubricStore.updateCriterion(criterionId, { weight });
        }
      }
    }

    editValue = '';
  }

  // Cancel cell edit
  function cancelEdit() {
    editingCell = null;
    editValue = '';
  }

  // Handle keyboard events for input fields
  /** @param {KeyboardEvent} event */
  function handleKeydown(event) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      saveCellEdit();
    } else if (event.key === 'Escape') {
      cancelEdit();
    }
  }

  // Handle keyboard events for textarea fields
  /** @param {KeyboardEvent} event */
  function handleTextareaKeydown(event) {
    // Allow Enter for new lines, save only on Ctrl+Enter or Escape to cancel
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      saveCellEdit();
    } else if (event.key === 'Escape') {
      cancelEdit();
    }
  }

  // Add new criterion
  function addCriterion() {
    /** @type {import('$lib/stores/rubricStore.svelte.js').NewCriterion} */
    const newCriterion = {
      name: ($locale ? $_('rubrics.editor.newCriterion') : 'New Criterion'),
      description: ($locale ? $_('rubrics.editor.newDescription') : 'Description of the new criterion'),
      weight: 10,
      levels: []
    };

    // Include levels from all criteria, including a column absent on the first row.
    if (columns.length) {
      newCriterion.levels = columns.map(level => ({
        score: level.score,
        label: level.label,
        description: ($locale ? $_('rubrics.editor.newLevelDescription') : 'Description for this level')
      }));
    } else {
      // Default levels
      newCriterion.levels = [
        { score: 4, label: ($locale ? $_('rubrics.editor.exemplary') : 'Exemplary'), description: ($locale ? $_('rubrics.editor.strong') : 'Demonstrates comprehensive understanding') },
        { score: 3, label: ($locale ? $_('rubrics.editor.proficient') : 'Proficient'), description: ($locale ? $_('rubrics.editor.adequate') : 'Demonstrates adequate understanding') },
        { score: 2, label: ($locale ? $_('rubrics.editor.developing') : 'Developing'), description: ($locale ? $_('rubrics.editor.partial') : 'Demonstrates partial understanding') },
        { score: 1, label: ($locale ? $_('rubrics.editor.beginning') : 'Beginning'), description: ($locale ? $_('rubrics.editor.limited') : 'Demonstrates limited understanding') }
      ];
    }

    rubricStore.addCriterion(newCriterion);
  }

  // Open remove criterion modal
  /** @param {string} criterionId */
  function removeCriterion(criterionId) {
    criterionToDelete = criterionId;
    showDeleteCriterionModal = true;
  }
  
  // Confirm remove criterion
  function confirmRemoveCriterion() {
    if (criterionToDelete) {
      rubricStore.removeCriterion(criterionToDelete);
    }
    showDeleteCriterionModal = false;
    criterionToDelete = null;
  }
  
  // Cancel remove criterion
  function cancelRemoveCriterion() {
    showDeleteCriterionModal = false;
    criterionToDelete = null;
  }

  // Add new performance level
  function addLevel() {
    const newLevel = {
      score: Math.max(0, ...columns.map(column => column.score)) + 1,
      label: ($locale ? $_('rubrics.editor.advanced') : 'Advanced'),
      description: ($locale ? $_('rubrics.editor.advancedDescription') : 'Advanced performance level')
    };

    rubricStore.addLevel(newLevel);
  }

  // Open remove level modal
  /** @param {string} key */
  function removeLevel(key) {
    levelToDelete = key;
    showDeleteLevelModal = true;
  }
  
  // Confirm remove level
  function confirmRemoveLevel() {
    if (levelToDelete) {
      rubricStore.removeLevel(levelToDelete);
    }
    showDeleteLevelModal = false;
    levelToDelete = null;
  }
  
  // Cancel remove level
  function cancelRemoveLevel() {
    showDeleteLevelModal = false;
    levelToDelete = null;
  }

  // Calculate total weight percentage
  function getTotalWeight() {
    if (!rubricStore.rubric?.criteria?.length) return 0;
    
    return rubricStore.rubric.criteria.reduce((sum, criterion) => {
      const weight = Number(criterion.weight) || 0;
      return sum + weight;
    }, 0);
  }

  // Derived state for total weight
  let totalWeight = $derived(getTotalWeight());
</script>

<div class="bg-white shadow rounded-lg">
  <div class="px-6 py-4 border-b border-gray-200">
    <div class="flex justify-between items-center">
      <h3 class="text-lg font-medium text-gray-900">{($locale ? $_('rubrics.editor.title') : 'Rubric Criteria')}</h3>
      {#if isEditMode}
        <div class="flex space-x-2">
          <button
            onclick={isEditMode ? addCriterion : null}
            disabled={!isEditMode}
            class="inline-flex items-center px-3 py-1 border border-gray-300 rounded-md text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <svg class="-ml-1 mr-1 h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6v6m0 0v6m0-6h6m-6 0H6"/>
            </svg>
            {($locale ? $_('rubrics.form.addCriterion') : 'Add Criterion')}
          </button>
          <button
            onclick={isEditMode ? addLevel : null}
            disabled={!isEditMode}
            class="inline-flex items-center px-3 py-1 border border-gray-300 rounded-md text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            <svg class="-ml-1 mr-1 h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6v6m0 0v6m0-6h6m-6 0H6"/>
            </svg>
            {($locale ? $_('rubrics.form.addLevel') : 'Add Level')}
          </button>
        </div>
      {/if}
    </div>
  </div>

  <div class="overflow-x-auto">
    <table class="min-w-full divide-y divide-gray-200">
      <thead class="bg-gray-50">
        <tr>
          <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
            {($locale ? $_('rubrics.editor.criterion') : 'Criterion')}
          </th>
          <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
            {($locale ? $_('rubrics.editor.weight') : 'Weight')}
          </th>
          {#each columns as levelTemplate}
            <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
              <div class="flex items-center justify-between">
                <span>{levelTemplate.label || ($locale ? $_('rubrics.editor.level') : 'Level')} ({levelTemplate.score ?? '?'})</span>
                {#if isEditMode && levelTemplate.removable}
                  <button
                    onclick={() => isEditMode && removeLevel(levelTemplate.key)}
                    disabled={!isEditMode}
                    class="ml-2 text-red-400 hover:text-red-600 disabled:opacity-50 disabled:cursor-not-allowed"
                    title={($locale ? $_('rubrics.editor.removeLevel') : 'Remove this level')}
                  >
                    <svg class="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"/>
                    </svg>
                  </button>
                {/if}
              </div>
            </th>
          {/each}
          {#if isEditMode}
            <th class="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
              {($locale ? $_('rubrics.editor.actions') : 'Actions')}
            </th>
          {/if}
        </tr>
      </thead>
      <tbody class="bg-white divide-y divide-gray-200">
        {#each rubricStore.rubric?.criteria || [] as criterion, criterionIndex}
          <tr class="hover:bg-gray-50">
            <!-- Criterion Name and Description -->
            <td class="px-6 py-4">
              <div class="space-y-2">
                {#if editingCell?.criterionId === criterion.id && editingCell?.field === 'name' && !editingCell?.levelId}
                  <input
                    type="text"
                    bind:value={editValue}
                    onkeydown={handleKeydown}
                    onblur={saveCellEdit}
                    class="w-full px-2 py-1 border-2 border-blue-500 rounded text-sm focus:ring-blue-500 focus:border-blue-600 shadow-lg"
                    use:focusInput
                    placeholder={($locale ? $_('rubrics.editor.criterionNameHint') : 'Enter criterion name (Enter to save, Esc to cancel)')}
                  />
                {:else}
                  <div
                    onclick={() => isEditMode && startEditing(criterion.id, null, 'name', criterion.name)}
                    onkeydown={(e) => e.key === 'Enter' && isEditMode && startEditing(criterion.id, null, 'name', criterion.name)}
                    role="button"
                    tabindex="0"
                    class="{isEditMode ? 'cursor-pointer hover:bg-blue-50 hover:border-blue-200 border border-transparent' : 'cursor-default'} p-1 rounded text-sm font-medium text-gray-900"
                  >
                    {criterion.name || ($locale ? $_('rubrics.editor.unnamed') : 'Unnamed Criterion')}
                  </div>
                {/if}

                {#if editingCell?.criterionId === criterion.id && editingCell?.field === 'description' && !editingCell?.columnKey}
                  <textarea
                    bind:value={editValue}
                    onkeydown={handleTextareaKeydown}
                    onblur={saveCellEdit}
                    rows="2"
                    class="w-full px-2 py-1 border-2 border-blue-500 rounded text-sm focus:ring-blue-500 focus:border-blue-600 shadow-lg"
                    use:focusInput
                    placeholder={($locale ? $_('rubrics.editor.descriptionHint') : 'Enter criterion description (Ctrl+Enter to save, Esc to cancel)')}
                  ></textarea>
                {:else}
                  <div
                    onclick={() => isEditMode && startEditing(criterion.id, null, 'description', criterion.description)}
                    onkeydown={(e) => e.key === 'Enter' && isEditMode && startEditing(criterion.id, null, 'description', criterion.description)}
                    role="button"
                    tabindex="0"
                    class="{isEditMode ? 'cursor-pointer hover:bg-blue-50 hover:border-blue-200 border border-transparent' : 'cursor-default'} p-1 rounded text-sm text-gray-600"
                  >
                    {criterion.description || ($locale ? $_('rubrics.editor.noDescription') : 'No description')}
                  </div>
                {/if}
              </div>
            </td>

            <!-- Weight -->
            <td class="px-6 py-4 whitespace-nowrap">
              {#if editingCell?.criterionId === criterion.id && editingCell?.field === 'weight' && !editingCell?.levelId}
                <input
                  type="number"
                  min="0"
                  max="100"
                  bind:value={editValue}
                  onkeydown={handleKeydown}
                  onblur={saveCellEdit}
                  class="w-16 px-2 py-1 border-2 border-blue-500 rounded text-sm focus:ring-blue-500 focus:border-blue-600 shadow-lg"
                  use:focusInput
                  placeholder="%"
                />
              {:else}
                <div
                  onclick={() => isEditMode && startEditing(criterion.id, null, 'weight', criterion.weight?.toString())}
                  onkeydown={(e) => e.key === 'Enter' && isEditMode && startEditing(criterion.id, null, 'weight', criterion.weight?.toString())}
                  role="button"
                  tabindex="0"
                  class="{isEditMode ? 'cursor-pointer hover:bg-blue-50 hover:border-blue-200 border border-transparent' : 'cursor-default'} p-1 rounded text-sm text-center font-medium"
                >
                  {criterion.weight || 0}%
                </div>
              {/if}
            </td>

            <!-- Performance Levels -->
            {#each columns as levelTemplate}
              {@const level = levelTemplate.cells[criterionIndex]}
              <td class="px-6 py-4">
                {#if editingCell?.criterionId === criterion.id && editingCell?.columnKey === levelTemplate.key && editingCell?.field === 'description'}
                  <textarea
                    bind:value={editValue}
                    onkeydown={handleTextareaKeydown}
                    onblur={saveCellEdit}
                    rows="3"
                    class="w-full px-2 py-1 border-2 border-blue-500 rounded text-sm focus:ring-blue-500 focus:border-blue-600 shadow-lg"
                    use:focusInput
                    placeholder={($locale ? $_('rubrics.editor.levelHint') : 'Enter level description (Ctrl+Enter to save, Esc to cancel)')}
                  ></textarea>
                {:else}
                  <div
                    onclick={() => isEditMode && startEditingLevel(criterion, levelTemplate, level)}
                    onkeydown={(e) => e.key === 'Enter' && isEditMode && startEditingLevel(criterion, levelTemplate, level)}
                    role="button"
                    tabindex={isEditMode ? 0 : -1}
                    class="{isEditMode ? 'cursor-pointer hover:bg-blue-50 hover:border-blue-200 border border-transparent' : 'cursor-default'} p-2 rounded text-sm text-gray-700 min-h-[60px]"
                  >
                    {#if level?.label && level.label !== levelTemplate.label}
                      <strong>{level.label}</strong><br />
                    {/if}
                    {level?.description || ($locale ? $_('rubrics.editor.noDescription') : 'No description')}
                  </div>
                {/if}
              </td>
            {/each}

            {#if isEditMode}
              <!-- Actions -->
              <td class="px-6 py-4 whitespace-nowrap text-right text-sm font-medium">
                {#if (rubricStore.rubric?.criteria?.length ?? 0) > 1}
                  <button
                    onclick={() => isEditMode && removeCriterion(criterion.id)}
                    disabled={!isEditMode}
                    class="text-red-600 hover:text-red-900 disabled:opacity-50 disabled:cursor-not-allowed"
                    title={($locale ? $_('rubrics.editor.removeCriterion') : 'Remove criterion')}
                  >
                    <svg class="h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16"/>
                    </svg>
                  </button>
                {/if}
              </td>
            {/if}
          </tr>
        {/each}

        <!-- Total Weight Row -->
        {#if rubricStore.rubric?.criteria?.length}
          <tr class="bg-gray-50 border-t-2 border-gray-300 font-semibold">
            <td class="px-6 py-4 text-sm text-gray-900" colspan="2">
              {($locale ? $_('rubrics.editor.total') : 'Total')}
            </td>
            <td class="px-6 py-4 text-sm text-center">
              <div class="flex items-center justify-center">
                <span class="{totalWeight === 100 ? 'text-green-600' : totalWeight > 100 ? 'text-red-600' : 'text-yellow-600'}">
                  {totalWeight.toFixed(1)}%
                </span>
                {#if totalWeight === 100}
                  <svg class="ml-2 h-5 w-5 text-green-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z"/>
                  </svg>
                {:else if totalWeight > 100}
                  <svg class="ml-2 h-5 w-5 text-red-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 8v4m0 4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z"/>
                  </svg>
                {:else}
                  <svg class="ml-2 h-5 w-5 text-yellow-600" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"/>
                  </svg>
                {/if}
              </div>
              {#if totalWeight !== 100}
                <div class="text-xs {totalWeight > 100 ? 'text-red-500' : 'text-yellow-500'} mt-1">
                  {totalWeight > 100 ? ($locale ? $_('rubrics.editor.tooMuch') : 'Exceeds 100%') : ($locale ? $_('rubrics.editor.tooLittle') : 'Should equal 100%')}
                </div>
              {/if}
            </td>
            <!-- Empty cells for performance levels -->
            {#each columns as _}
              <td class="px-6 py-4"></td>
            {/each}
            <!-- Empty cell for actions -->
            {#if isEditMode}
              <td class="px-6 py-4"></td>
            {/if}
          </tr>
        {/if}
      </tbody>
    </table>
  </div>

  <!-- Validation Errors -->
  {#if rubricStore.error}
    <div class="px-6 py-4 bg-red-50 border-t border-red-200">
      <div class="text-sm text-red-700">{rubricStore.error}</div>
    </div>
  {/if}

  <!-- Empty State -->
  {#if isEditMode && !rubricStore.rubric?.criteria?.length}
    <div class="px-6 py-12 text-center">
      <svg class="mx-auto h-12 w-12 text-gray-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/>
      </svg>
      <h3 class="mt-2 text-sm font-medium text-gray-900">{($locale ? $_('rubrics.editor.noCriteria') : 'No criteria yet')}</h3>
      <p class="mt-1 text-sm text-gray-500">{($locale ? $_('rubrics.editor.addFirst') : 'Get started by adding your first criterion.')}</p>
      <div class="mt-6">
        <button
          onclick={addCriterion}
          class="inline-flex items-center px-4 py-2 border border-transparent shadow-sm text-sm font-medium rounded-md text-white bg-blue-600 hover:bg-blue-700"
        >
          <svg class="-ml-1 mr-2 h-5 w-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6v6m0 0v6m0-6h6m-6 0H6"/>
          </svg>
          {($locale ? $_('rubrics.form.addCriterion') : 'Add Criterion')}
        </button>
      </div>
    </div>
  {/if}
</div>

<!-- Remove Criterion Confirmation Modal -->
<ConfirmationModal
    bind:isOpen={showDeleteCriterionModal}
    title={($locale ? $_('rubrics.editor.removeCriterion') : 'Remove criterion')}
    message={($locale ? $_('rubrics.editor.confirmCriterion') : 'Remove this criterion and its level descriptions?')}
    confirmText={($locale ? $_('rubrics.editor.remove') : 'Remove')}
    variant="danger"
    onconfirm={confirmRemoveCriterion}
    oncancel={cancelRemoveCriterion}
/>

<!-- Remove Level Confirmation Modal -->
<ConfirmationModal
    bind:isOpen={showDeleteLevelModal}
    title={($locale ? $_('rubrics.editor.levelTitle') : 'Remove Performance Level')}
    message={($locale ? $_('rubrics.editor.confirmLevel') : 'Remove this column and its descriptions from all criteria? You can undo this edit before saving.')}
    confirmText={($locale ? $_('rubrics.editor.remove') : 'Remove')}
    variant="danger"
    onconfirm={confirmRemoveLevel}
    oncancel={cancelRemoveLevel}
/>

