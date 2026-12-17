<script>
    import { _ } from '$lib/i18n';
    import { getCreatorSettings, saveCreatorSettings, deleteCreatorSettings } from '$lib/services/ltiCreatorSettings';

    /** @type {{org?: string|null, slug?: string|null}} */
    let { org = null, slug = null } = $props();
    /** @type {import('$lib/services/ltiCreatorSettings').CreatorSettings | null} */
    let current = $state(null);
    const emptyDraft = () => ({ oauth_consumer_key: '', oauth_consumer_secret: '', enabled: true });
    let draft = $state(emptyDraft());
    let loading = $state(true);
    let saving = $state(false);
    /** @type {{key: string} | {message: string} | null} */
    let error = $state(null);
    let notice = $state('');
    let revealed = $state(false);
    const dirty = $derived.by(() => {
        if (!current) return false;
        return draft.oauth_consumer_key !== (current.oauth_consumer_key || '') ||
            !!draft.oauth_consumer_secret || draft.enabled !== current.enabled;
    });

    // A slow read or save for a previous organization must never populate the current form.
    let requestId = 0;
    $effect(() => {
        const target = org;
        const controller = new AbortController();
        const id = ++requestId;
        current = null;
        draft = emptyDraft();
        revealed = false;
        saving = false;
        notice = '';
        void load(target, id, controller.signal);
        return () => { controller.abort(); ++requestId; };
    });

    /** @param {string|null} target @param {number} id @param {AbortSignal} [signal] */
    async function load(target, id, signal) {
        loading = true;
        error = null;
        try {
            const settings = await getCreatorSettings(target, signal);
            if (requestId !== id) return false;
            current = settings;
            draft = { oauth_consumer_key: settings.oauth_consumer_key || '', oauth_consumer_secret: '', enabled: settings.enabled };
            revealed = false;
            return true;
        } catch (problem) {
            if (requestId === id) {
                current = null;
                error = problem instanceof Error ? { message: problem.message } : { key: 'ltiCreatorSettings.loadError' };
            }
            return false;
        } finally {
            if (requestId === id) loading = false;
        }
    }

    /** @param {'save'|'delete'} action */
    async function change(action) {
        if (saving || loading || !current) return;
        const target = org, id = requestId;
        notice = '';
        error = null;
        if (action === 'save' && !current.has_key && (!draft.oauth_consumer_key || !draft.oauth_consumer_secret)) {
            error = { key: 'ltiCreatorSettings.required' };
            return;
        }
        saving = true;
        try {
            if (action === 'save') await saveCreatorSettings(target, draft);
            else await deleteCreatorSettings(target);
            if (requestId !== id) return;
            draft.oauth_consumer_secret = '';
            revealed = false;
            if (await load(target, id) && requestId === id) {
                notice = action === 'save' ? 'ltiCreatorSettings.saved' : 'ltiCreatorSettings.deleted';
            }
        } catch (problem) {
            if (requestId === id) error = problem instanceof Error ? { message: problem.message } : { key: 'ltiCreatorSettings.saveError' };
        } finally {
            if (requestId === id) saving = false;
        }
    }
</script>

<div class="bg-white overflow-hidden shadow rounded-lg">
    <div class="px-4 py-5 sm:p-6">
        <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('ltiCreatorSettings.title')}</h3>
        <p class="text-sm text-gray-600 mb-4">
            {$_('ltiCreatorSettings.intro')}
        </p>

        <!-- Loading State -->
        {#if loading}
            <div class="flex items-center justify-center py-8">
                <div class="inline-block animate-spin rounded-full h-6 w-6 border-b-2 border-brand mr-3"></div>
                <span class="text-gray-500">{$_('ltiCreatorSettings.loading')}</span>
            </div>
        {:else}
            <!-- Error Message -->
            {#if error}
                <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                    <span class="block sm:inline">{'message' in error ? error.message : $_(error.key)}</span>
                </div>
            {/if}

            <!-- Success Message -->
            {#if notice}
                <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded relative" role="status">{$_(notice)}</div>
            {/if}

            {#if !current}
                <button type="button" class="font-medium text-brand underline"
                    onclick={() => load(org, requestId)}>{$_('ltiCreatorSettings.retry')}</button>
            {:else}
            <fieldset class="min-w-0" disabled={saving} oninput={() => { notice = ''; error = null; }}>
                <div class="mb-6 p-4 bg-gray-50 rounded-lg">
                    <h4 class="text-sm font-medium text-gray-700 mb-2">{$_('ltiCreatorSettings.status')}</h4>
                    {#if current.has_key}
                        <div class="flex items-center mb-2">
                            <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium {current.enabled ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'}">
                                {current.enabled ? $_('ltiCreatorSettings.enabled') : $_('ltiCreatorSettings.disabled')}
                            </span>
                        </div>
                        <p class="text-sm text-gray-600">
                            <strong>{$_('ltiCreatorSettings.key')}</strong> <code class="bg-gray-100 px-1 rounded">{current.oauth_consumer_key}</code>
                        </p>
                        {#if current.launch_url}
                            <p class="text-sm text-gray-600 mt-1">
                                <strong>{$_('ltiCreatorSettings.launch')}</strong> <code class="bg-gray-100 px-1 rounded text-xs">{current.launch_url}</code>
                            </p>
                        {/if}
                    {:else}
                        <p class="text-sm text-gray-500">{$_('ltiCreatorSettings.empty')}</p>
                    {/if}
                </div>

                <!-- Configuration Form -->
                <div class="space-y-4">
                    <div class="flex items-center">
                        <input
                            id="lti-creator-enabled"
                            type="checkbox"
                            bind:checked={draft.enabled}
                            class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded"
                        >
                        <label for="lti-creator-enabled" class="ml-2 block text-sm text-gray-700">
                            {$_('ltiCreatorSettings.enable')}
                        </label>
                    </div>

                    <!-- Consumer Key -->
                    <div>
                        <label for="lti-consumer-key" class="block text-sm font-medium text-gray-700">
                            {$_('ltiCreatorSettings.keyLabel')}
                        </label>
                        <input
                            id="lti-consumer-key"
                            type="text"
                            autocomplete="off"
                            bind:value={draft.oauth_consumer_key}
                            placeholder={$_('ltiCreatorSettings.example')}
                            class="mt-1 block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 focus:outline-none focus:ring-brand focus:border-brand sm:text-sm"
                        >
                        <p class="mt-1 text-xs text-gray-500">
                            {$_('ltiCreatorSettings.unique')} <code>{org || slug || 'orgslug'}_creator</code>.
                        </p>
                    </div>

                    <!-- Consumer Secret -->
                    <div>
                        <label for="lti-consumer-secret" class="block text-sm font-medium text-gray-700">
                            {$_('ltiCreatorSettings.secretLabel')}
                        </label>
                        <div class="relative mt-1">
                            <input
                                id="lti-consumer-secret"
                                type={revealed && draft.oauth_consumer_secret ? 'text' : 'password'}
                                autocomplete="new-password"
                                bind:value={draft.oauth_consumer_secret}
                                placeholder={current.has_key ? $_('ltiCreatorSettings.keep') : $_('ltiCreatorSettings.enter')}
                                class="block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 {draft.oauth_consumer_secret ? 'pr-10' : ''} focus:outline-none focus:ring-brand focus:border-brand sm:text-sm"
                            >
                            {#if draft.oauth_consumer_secret}
                                <button
                                    type="button"
                                    aria-label={revealed ? $_('ltiCreatorSettings.hide') : $_('ltiCreatorSettings.show')}
                                    onclick={() => revealed = !revealed}
                                    class="absolute inset-y-0 right-0 pr-3 flex items-center text-gray-400 hover:text-gray-600"
                                >
                                    {#if revealed}
                                        <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21" />
                                        </svg>
                                    {:else}
                                        <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                                        </svg>
                                    {/if}
                                </button>
                            {/if}
                        </div>
                        <p class="mt-1 text-xs text-gray-500">
                            {$_('ltiCreatorSettings.hint')}
                        </p>
                    </div>

                    <!-- LTI Information Box -->
                    <div class="mt-4 p-4 bg-blue-50 border-l-4 border-blue-400 rounded">
                        <h4 class="text-sm font-medium text-blue-800 mb-2">{$_('ltiCreatorSettings.setup')}</h4>
                        <ol class="text-xs text-blue-700 space-y-1 list-decimal pl-4">
                            <li>{$_('ltiCreatorSettings.addTool')}</li>
                            <li>{$_('ltiCreatorSettings.setUrl')} <code class="bg-blue-100 px-1 rounded">{current.launch_url || '/lamb/v1/lti_creator/launch'}</code></li>
                            <li>{$_('ltiCreatorSettings.copy')}</li>
                            <li>{$_('ltiCreatorSettings.automatic')}</li>
                        </ol>
                    </div>

                    <!-- Action Buttons -->
                    <div class="flex items-center justify-between pt-4 border-t border-gray-200">
                        <button
                            class="text-white font-semibold py-2 px-4 rounded focus:outline-none focus:shadow-outline transition-colors {dirty ? 'bg-brand hover:bg-brand-dark' : 'bg-gray-300 cursor-not-allowed'}"
                            type="button"
                            onclick={() => change('save')}
                            disabled={!dirty || saving}
                        >
                            {current.has_key ? $_('ltiCreatorSettings.update') : $_('ltiCreatorSettings.create')}
                        </button>
                        {#if current.has_key}
                            <button
                                class="text-red-600 hover:text-red-800 font-semibold py-2 px-4 rounded focus:outline-none focus:shadow-outline"
                                type="button"
                                onclick={() => change('delete')}
                            >
                                {$_('ltiCreatorSettings.remove')}
                            </button>
                        {/if}
                    </div>

                    <!-- Security Note -->
                    <div class="mt-4 p-3 bg-yellow-50 border-l-4 border-yellow-400 rounded">
                        <p class="text-xs text-yellow-700">
                            {$_('ltiCreatorSettings.rights')}
                        </p>
                    </div>
                </div>
            </fieldset>
            {/if}
        {/if}
    </div>
</div>
