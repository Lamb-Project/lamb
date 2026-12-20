<script>
  import { teamMember, workspace } from '$lib/session/team';
  import { onMount } from 'svelte';
  import PromptSnippets from '$lib/components/promptTemplates/PromptSnippets.svelte';
  import { _, locale } from '$lib/i18n';
  import { TemplatePager } from '$lib/stores/templatePager.svelte';
  /** @typedef {import('$lib/stores/templatePager.svelte').PromptTemplate} PromptTemplate */
  import {
    createTemplate, updateTemplate, deleteTemplate, duplicateTemplate,
    toggleTemplateSharing, downloadTemplatesExport
  } from '$lib/services/templateService';
  
  // Import filtering/pagination components
  import Pagination from '$lib/components/common/Pagination.svelte';
  import FilterBar from '$lib/components/common/FilterBar.svelte';
  import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
  import AssistantPromptPicker from './AssistantPromptPicker.svelte';
  
  let { standalone = false } = $props();

  // View state
  let view = $state('list'); // 'list' | 'create' | 'edit' | 'view'
  /** @type {PromptTemplate | null} */
  let editingTemplate = $state(null);
  let showDeleteModal = $state(false);
  /** @type {PromptTemplate | null} */
  let templateToDelete = $state(null);
  let isDeleting = $state(false);
  let showImportModal = $state(false);
  
  // Form state
  let formData = $state({
    name: '',
    description: '',
    system_prompt: '',
    prompt_template: '',
    is_shared: false
  });
  
  const pager = new TemplatePager();
  /** @type {number[]} */
  let selectedTemplateIds = $state([]);
  let busy = $state(false);
  let problem = $state('');
  let mounted = false;

  onMount(() => {
    mounted = true;
    void pager.refresh();
    return () => {
      mounted = false;
      pager.cancel();
    };
  });

  function clearSelection() {
    selectedTemplateIds = [];
  }

  /** @param {'my' | 'shared'} tab */
  function handleTabSwitch(tab) {
    clearSelection();
    problem = '';
    void pager.change({ tab, search: '' });
  }

  function handleClearFilters() {
    void pager.change({ search: '', sortBy: 'updated_at', sortOrder: 'desc' });
  }

  function handleCancelDeleteModal() {
    showDeleteModal = false;
    templateToDelete = null;
  }
  
  // Handle create new template
  function handleCreate() {
    formData = {
      name: '',
      description: '',
      system_prompt: '',
      prompt_template: '',
      is_shared: false
    };
    editingTemplate = null;
    view = 'create';
  }
  
  // Handle view template (clicking on template in list)
  /** @param {PromptTemplate} template */
  function handleView(template) {
    editingTemplate = template;
    formData = {
      name: template.name,
      description: template.description || '',
      system_prompt: template.system_prompt || '',
      prompt_template: template.prompt_template || '',
      is_shared: template.is_shared
    };
    view = 'view';
  }
  
  // Handle edit template
  /** @param {PromptTemplate} template */
  function handleEdit(template) {
    editingTemplate = template;
    formData = {
      name: template.name,
      description: template.description || '',
      system_prompt: template.system_prompt || '',
      prompt_template: template.prompt_template || '',
      is_shared: template.is_shared
    };
    view = 'edit';
  }
  
  /** @param {number} id */
  function toggleTemplateSelection(id) {
    selectedTemplateIds = selectedTemplateIds.includes(id)
      ? selectedTemplateIds.filter(other => other !== id)
      : [...selectedTemplateIds, id];
  }

  /** @param {import('$lib/stores/templatePager.svelte').AssistantPrompt} assistant */
  function handleSelectAssistant(assistant) {
    formData.system_prompt = assistant.system_prompt || '';
    formData.prompt_template = assistant.prompt_template || '';
    if (!formData.name) {
      formData.name = $_('templatePages.fromAssistant', { values: { name: assistant.name } });
    }
    showImportModal = false;
  }
  
  /** @param {() => Promise<void>} action */
  async function commitChange(action) {
    if (busy) return;
    busy = true;
    problem = '';
    try {
      await action();
      if (mounted) {
        view = 'list';
        editingTemplate = null;
        await pager.refresh();
      }
    } catch {
      problem = 'action';
    } finally {
      busy = false;
    }
  }

  async function handleSave() {
    await commitChange(async () => {
      const expected = editingTemplate?.id;
      const result = expected
        ? await updateTemplate(expected, formData)
        : await createTemplate(formData);
      if (!Number.isSafeInteger(result?.id) || result.id <= 0 || (expected && result.id !== expected)) {
        throw new Error('Missing template receipt');
      }
    });
  }

  function handleCancel() {
    if (busy) return;
    view = 'list';
    editingTemplate = null;
    if (problem) void pager.refresh();
    problem = '';
  }

  /** @param {PromptTemplate} template */
  function handleDeleteRequest(template) {
    templateToDelete = template;
    showDeleteModal = true;
  }

  async function handleDeleteConfirm() {
    if (!templateToDelete || busy) return;
    const id = templateToDelete.id;
    isDeleting = true;
    try {
      await commitChange(async () => {
        await deleteTemplate(id);
        selectedTemplateIds = selectedTemplateIds.filter(item => item !== id);
      });
    } finally {
      isDeleting = false;
      handleCancelDeleteModal();
    }
  }

  /** @param {PromptTemplate} template */
  async function handleDuplicate(template) {
    await commitChange(async () => {
      const copy = await duplicateTemplate(template.id);
      if (!Number.isSafeInteger(copy?.id) || copy.id <= 0 || copy.id === template.id) {
        throw new Error('Missing copy receipt');
      }
    });
  }

  /** @param {PromptTemplate} template */
  async function handleToggleSharing(template) {
    await commitChange(async () => {
      const saved = await toggleTemplateSharing(template.id, !template.is_shared);
      if (saved?.id !== template.id || saved.is_shared !== !template.is_shared) {
        throw new Error('Missing visibility receipt');
      }
    });
  }

  async function handleExport() {
    if (busy || !selectedTemplateIds.length) return;
    busy = true;
    problem = '';
    try {
      await downloadTemplatesExport([...selectedTemplateIds]);
      clearSelection();
    } catch {
      problem = 'export';
    } finally {
      busy = false;
    }
  }
</script>

<div class="w-full" aria-busy={busy}>
  {#if problem}
    <p role="alert" class="mb-4 rounded bg-red-50 px-4 py-3 text-red-700">
      {problem === 'export' ? $_('templatePages.export') : $_('templatePages.action')}
    </p>
  {/if}
  {#if view === 'list'}
    {#if standalone}
      <header class="mb-8 px-6">
        <h1 class="text-3xl font-bold text-gray-900">
          {$locale ? $_('promptTemplates.title') : 'Prompt Templates'}
        </h1>
        <p class="mt-2 text-sm text-gray-600">
          {$locale ? $_('promptTemplates.description') : 'Create and manage reusable prompt templates for your assistants'}
        </p>
      </header>
    {/if}

  <!-- List View -->
    <div class="bg-white shadow rounded-lg" inert={busy}>
      <!-- Tabs and Actions -->
      <div class="border-b border-gray-200">
        <div class="flex justify-between items-center px-6 py-4">
          <div class="flex space-x-4">
            <button
              onclick={() => handleTabSwitch('my')}
              class="px-4 py-2 text-sm font-medium rounded-md {pager.tab === 'my' ? 'bg-brand text-white' : 'text-gray-600 hover:text-gray-900'}"
            >
              {$locale ? $_('promptTemplates.myTemplates', { default: 'My Templates' }) : 'My Templates'}
              {#if pager.tab === 'my' && !pager.loading && !pager.error}
                <span class="ml-2 bg-white bg-opacity-30 text-white py-0.5 px-2 rounded-full text-xs">
                  {pager.total}
                </span>
              {/if}
            </button>
            <button
              onclick={() => handleTabSwitch('shared')}
              class="px-4 py-2 text-sm font-medium rounded-md {pager.tab === 'shared' ? 'bg-brand text-white' : 'text-gray-600 hover:text-gray-900'}"
            >
              {$locale ? $_('promptTemplates.sharedTemplates', { default: 'Shared Templates' }) : 'Shared Templates'}
              {#if pager.tab === 'shared' && !pager.loading && !pager.error}
                <span class="ml-2 bg-white bg-opacity-30 text-white py-0.5 px-2 rounded-full text-xs">
                  {pager.total}
                </span>
              {/if}
            </button>
          </div>
          
          <div class="flex space-x-2">
            {#if selectedTemplateIds.length > 0}
              <button
                onclick={handleExport}
                class="px-4 py-2 text-sm font-medium text-white bg-green-600 hover:bg-green-700 rounded-md"
              >
                {$locale ? $_('promptTemplates.export', { default: 'Export' }) : 'Export'} ({selectedTemplateIds.length})
              </button>
              <button
                onclick={clearSelection}
                class="px-4 py-2 text-sm font-medium text-gray-700 bg-gray-200 hover:bg-gray-300 rounded-md"
              >
                {$locale ? $_('common.clearSelection', { default: 'Clear' }) : 'Clear'}
              </button>
            {/if}
            {#if !workspace?.support && pager.tab === 'my'}
              <button
                onclick={handleCreate}
                class="px-4 py-2 text-sm font-medium text-white bg-brand hover:bg-brand-hover rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand"
              >
                + {$locale ? $_('promptTemplates.createNew', { default: 'New Template' }) : 'New Template'}
              </button>
            {/if}
          </div>
        </div>
      </div>

      <!-- Info message for shared tab -->
      {#if pager.tab === 'shared'}
        <div class="mx-6 mt-4 mb-4 p-3 bg-blue-50 border border-blue-200 rounded-md">
          <div class="flex">
            <div class="flex-shrink-0">
              <svg class="h-5 w-5 text-blue-400" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="currentColor">
                <path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clip-rule="evenodd" />
              </svg>
            </div>
            <div class="ml-3">
              <p class="text-sm text-blue-700">
                {$locale ? $_('promptTemplates.sharedTabInfo', { default: 'Note: Templates you own will not appear in this list, even if they are shared. Your own shared templates can be found in the "My Templates" tab.' }) : 'Note: Templates you own will not appear in this list, even if they are shared. Your own shared templates can be found in the "My Templates" tab.'}
              </p>
            </div>
          </div>
        </div>
      {/if}

      <!-- Filter Bar -->
      <FilterBar
        searchPlaceholder={$locale ? $_('promptTemplates.searchPlaceholder', { default: 'Search templates...' }) : 'Search templates...'}
        searchValue={pager.search}
        filters={[]}
        filterValues={{}}
        sortOptions={[
          { value: 'name', label: $locale ? $_('common.sortByName', { default: 'Name' }) : 'Name' },
          { value: 'updated_at', label: $locale ? $_('common.sortByUpdated', { default: 'Last Modified' }) : 'Last Modified' },
          { value: 'created_at', label: $locale ? $_('common.sortByCreated', { default: 'Created Date' }) : 'Created Date' }
        ]}
        sortBy={pager.sortBy}
        sortOrder={pager.sortOrder}
        on:searchChange={event => pager.change({ search: event.detail.value }, true)}
        on:sortChange={event => pager.change({ sortBy: event.detail.sortBy || 'updated_at', sortOrder: event.detail.sortOrder })}
        on:clearFilters={handleClearFilters}
      />
      
      <!-- Results count -->
      <div class="flex justify-between items-center mb-4 px-6">
        <div class="text-sm text-gray-600">
          {#if !pager.error && !pager.loading}
            {pager.search.trim()
              ? $_('templatePages.matches', { values: { count: pager.total } })
              : $_('templateList.count', { values: { count: pager.total } })}
          {/if}
        </div>
      </div>

      <!-- Templates List -->
      <div class="divide-y divide-gray-200">
        {#if pager.error}
          <div class="px-6 py-6 text-center" role="alert">
            {pager.error === 'length' ? $_('templatePages.length') : $_('templatePages.read')}
            {#if pager.error === 'read'}
              <button type="button" class="ml-2 underline" onclick={() => pager.refresh()}>{$_('common.retry')}</button>
            {/if}
          </div>
        {:else if pager.loading}
          <div class="px-6 py-12 text-center text-gray-500">
            {$locale ? $_('common.loading', { default: 'Loading...' }) : 'Loading...'}
          </div>
        {:else if pager.items.length === 0}
          {#if !pager.search.trim()}
            <!-- No templates at all -->
            <div class="px-6 py-12 text-center">
              <p class="text-gray-500">
                {pager.tab === 'my'
                  ? ($locale ? $_('promptTemplates.noTemplates', { default: 'No templates yet. Create your first template!' }) : 'No templates yet. Create your first template!')
                  : ($locale ? $_('promptTemplates.noShared', { default: 'No shared templates available' }) : 'No shared templates available')}
              </p>
            </div>
          {:else}
            <!-- No results match filters -->
            <div class="px-6 py-12 text-center">
              <p class="text-gray-500 mb-4">{$_('promptTemplates.noResults')}</p>
              <button 
                onclick={handleClearFilters}
                class="text-brand hover:text-brand-hover hover:underline focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand rounded-md px-3 py-1"
              >
                {$_('templateList.clear')}
              </button>
            </div>
          {/if}
        {:else}
          {#each pager.items as template (template.id)}
            <div class="px-6 py-4 hover:bg-gray-50">
              <div class="flex items-start justify-between">
                <div class="flex items-start space-x-3 flex-1">
                  {#if !workspace?.support}<input
                    type="checkbox"
                    aria-label={$_('templateList.select', { values: { name: template.name } })}
                    checked={selectedTemplateIds.includes(template.id)}
                    onchange={() => toggleTemplateSelection(template.id)}
                    data-template-id={template.id}
                    class="mt-1 h-4 w-4 text-brand rounded"
                  />{/if}
                  <button
                    onclick={() => handleView(template)}
                    data-template-id={template.id}
                    class="flex-1 text-left hover:bg-gray-50 rounded p-2 -m-2"
                  >
                    <h3 class="text-lg font-medium text-gray-900 hover:text-brand-hover">{template.name}</h3>
                    {#if template.description}
                      <p class="mt-1 text-sm text-gray-600">{template.description}</p>
                    {/if}
                    <div class="mt-2 flex items-center space-x-4 text-xs text-gray-500">
                      {#if template.owner_name}
                        <span>{$_('templateList.owner', { values: { name: template.owner_name } })}</span>
                      {/if}
                      {#if template.is_shared}
                        <span class="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-green-100 text-green-800">
                          {$_('templateList.shared')}
                        </span>
                      {/if}
                      <span>{$_('templateList.updated', { values: { date: new Date(template.updated_at * 1000).toLocaleDateString($locale || 'en') } })}</span>
                    </div>
                  </button>
                </div>
                
                <div class="flex space-x-2 ml-4">
                  {#if !workspace?.support && template.is_owner}
                    <button
                      onclick={() => handleEdit(template)}
                      data-template-id={template.id}
                      class="px-3 py-1 text-sm text-brand hover:text-brand-hover"
                    >
                      {$locale ? $_('common.edit', { default: 'Edit' }) : 'Edit'}
                    </button>
                    {#if !teamMember}<button
                      onclick={() => handleToggleSharing(template)}
                      data-template-id={template.id}
                      class="px-3 py-1 text-sm text-gray-600 hover:text-gray-700"
                    >
                      {template.is_shared ? $_('templateList.unshare') : $_('templateList.share')}
                    </button>{/if}
                    <button
                      onclick={() => handleDeleteRequest(template)}
                      data-template-id={template.id}
                      class="px-3 py-1 text-sm text-red-600 hover:text-red-700"
                    >
                      {$locale ? $_('common.delete', { default: 'Delete' }) : 'Delete'}
                    </button>
                  {/if}
                  {#if !workspace?.support}<button
                    onclick={() => handleDuplicate(template)}
                    data-template-id={template.id}
                    class="px-3 py-1 text-sm text-gray-600 hover:text-gray-700"
                  >
                    {$locale ? $_('common.duplicate', { default: 'Duplicate' }) : 'Duplicate'}
                  </button>{/if}
                </div>
              </div>
            </div>
          {/each}
        {/if}
      </div>
      
      <!-- Pagination -->
      {#if !pager.loading && !pager.error && pager.total > 0}
        <Pagination
          currentPage={pager.page}
          totalPages={pager.pages}
          totalItems={pager.total}
          itemsPerPage={pager.limit}
          itemsPerPageOptions={[5, 10, 25, 50, 100]}
          on:pageChange={event => pager.change({ page: event.detail.page })}
          on:itemsPerPageChange={event => pager.change({ limit: event.detail.itemsPerPage })}
        />
      {/if}
    </div>

  {:else if view === 'create' || view === 'edit' || view === 'view'}
    <!-- Create/Edit/View Form - WIDE LAYOUT -->
    <div class="bg-white shadow rounded-lg p-8 w-full mx-auto" style="max-width: 900px;">
      
      
      <!-- Header -->
      <div class="mb-6 pb-4 border-b border-gray-200 flex justify-between items-center">
        <h2 class="text-2xl font-bold text-gray-900">
          {view === 'view' ? $_('promptTemplates.viewTemplate') : editingTemplate ? $_('promptTemplates.editTemplate') : $_('promptTemplates.createTemplate')}
        </h2>
        {#if view === 'create'}
          <button
            onclick={() => { problem = ''; showImportModal = true; }}
            disabled={busy}
            class="px-4 py-2 border border-gray-300 text-sm rounded-md text-gray-700 bg-white hover:bg-gray-50"
          >
            {$_('promptTemplates.importFromAssistant')}
          </button>
        {/if}
      </div>
      
      <!-- Form -->
      <form inert={busy} onsubmit={(e) => { e.preventDefault(); handleSave(); }}>
        
        <!-- Name -->
        <div class="mb-6">
          <label for="name" class="block text-sm font-semibold text-gray-700 mb-2">
            {$_('promptTemplates.name')} *
          </label>
          <input
            type="text"
            id="name"
            maxlength="255"
            bind:value={formData.name}
            required
            disabled={view === 'view'}
            class="w-full px-4 py-3 text-base rounded-md border border-gray-300 shadow-sm focus:border-brand focus:ring-brand sm:text-sm {view === 'view' ? 'bg-gray-50' : ''}"
          />
        </div>

        <!-- Description -->
        <div class="mb-6">
          <label for="description" class="block text-sm font-semibold text-gray-700 mb-2">
            {$_('assistants.fields.description')}
          </label>
          <textarea
            id="description"
            maxlength="1000"
            bind:value={formData.description}
            rows="3"
            disabled={view === 'view'}
            class="w-full px-4 py-3 text-base rounded-md border border-gray-300 shadow-sm focus:border-brand focus:ring-brand sm:text-sm {view === 'view' ? 'bg-gray-50' : ''}"
            placeholder={$_('templateList.describe')}
          ></textarea>
        </div>

        <!-- System Prompt -->
        <div class="mb-6">
          <label for="system_prompt" class="block text-sm font-semibold text-gray-700 mb-2">
            {$_('promptTemplates.systemPrompt')}
          </label>
          <textarea
            id="system_prompt"
            bind:value={formData.system_prompt}
            rows="10"
            disabled={view === 'view'}
            class="w-full px-4 py-3 text-base rounded-md border border-gray-300 shadow-sm focus:border-brand focus:ring-brand font-mono sm:text-sm {view === 'view' ? 'bg-gray-50' : ''}"
            placeholder={$_('assistants.form.systemPrompt.placeholder')}
          ></textarea>
          {#if view !== 'view'}
            <PromptSnippets bind:value={formData.system_prompt} />
          {/if}
        </div>

        <!-- Prompt Template -->
        <div class="mb-6">
          <label for="prompt_template" class="block text-sm font-semibold text-gray-700 mb-2">
            {$_('promptTemplates.promptTemplate')}
          </label>
          <textarea
            id="prompt_template"
            bind:value={formData.prompt_template}
            rows="10"
            disabled={view === 'view'}
            class="w-full px-4 py-3 text-base rounded-md border border-gray-300 shadow-sm focus:border-brand focus:ring-brand font-mono sm:text-sm {view === 'view' ? 'bg-gray-50' : ''}"
            placeholder={$_('templateList.templateExample', { values: { context: '{context}', user_input: '{user_input}' } })}
          ></textarea>
          <p class="mt-2 text-xs text-gray-500">
            {$_('promptTemplates.templateHint', { values: { context: '{context}', user_input: '{user_input}' } })}
          </p>
        </div>

        <!-- Share Toggle -->
        {#if !workspace?.support && !teamMember && (!editingTemplate || editingTemplate.is_owner)}
          <div class="mb-8 flex items-center">
            <input
              type="checkbox"
              id="is_shared"
              bind:checked={formData.is_shared}
              disabled={view === 'view'}
              class="h-4 w-4 text-brand border-gray-300 rounded focus:ring-brand"
            />
            <label for="is_shared" class="ml-3 text-sm text-gray-700">
              {$_('promptTemplates.shareWithOrg')}
            </label>
          </div>
        {/if}

        <!-- Action Buttons -->
        <div class="pt-6 border-t border-gray-200 flex justify-end gap-3">
          {#if view === 'view'}
            <button
              type="button"
              onclick={handleCancel}
              class="px-6 py-2 text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand"
            >
              {$_('common.back')}
            </button>
            {#if !workspace?.support && editingTemplate?.is_owner}
              <button
                type="button"
                onclick={() => { view = 'edit'; }}
                class="px-6 py-2 text-sm font-medium text-white bg-brand hover:bg-brand-hover rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand"
              >
                {$_('common.edit')}
              </button>
            {/if}
          {:else}
            <button
              type="button"
              onclick={handleCancel}
              class="px-6 py-2 text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand"
            >
              {$_('common.cancel')}
            </button>
            <button
              type="submit"
              disabled={busy}
              class="px-6 py-2 text-sm font-medium text-white bg-brand hover:bg-brand-hover rounded-md shadow-sm focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand"
            >
              {busy ? $_('common.saving') : $_('common.save')}
            </button>
          {/if}
        </div>
      </form>
    </div>
  {/if}

  <!-- Delete Confirmation Modal -->
  <ConfirmationModal
    bind:isOpen={showDeleteModal}
    bind:isLoading={isDeleting}
    title={$locale ? $_('promptTemplates.confirmDelete', { default: 'Delete Template?' }) : 'Delete Template?'}
    message={$locale ? $_('promptTemplates.deleteWarning', { default: 'This action cannot be undone. The template will be permanently deleted.' }) : 'This action cannot be undone. The template will be permanently deleted.'}
    confirmText={$locale ? $_('common.delete', { default: 'Delete' }) : 'Delete'}
    cancelText={$locale ? $_('common.cancel', { default: 'Cancel' }) : 'Cancel'}
    variant="danger"
    onconfirm={handleDeleteConfirm}
    oncancel={handleCancelDeleteModal}
  />

  <!-- Import from Assistant Modal -->
  {#if showImportModal}
    <AssistantPromptPicker onpick={handleSelectAssistant} oncancel={() => showImportModal = false} />
  {/if}
</div>
