<script lang="ts">
    import { onMount } from 'svelte';
    import { _, locale } from '$lib/i18n';
    import { apiFetch } from '$lib/services/apiClient';
    import { getActivityLaunchUrl } from '$lib/config';
    import { confirmed, readSettings, submission, type Settings } from './courseTool';

    const path = '/admin/lti-global-config';
    let ltiGlobalConfig = $state.raw<Settings | null>(null);
    let ltiGlobalForm = $state({ consumer_key: '', consumer_secret: '' });
    let isLoadingLtiGlobal = $state(true);
    let saving = $state(false);
    let ltiGlobalSuccess = $state(false);
    let ltiGlobalError = $state('');
    let showLtiSecret = $state(false);
    let ltiCopied = $state('');
    let ltiLaunchUrl = $derived(getActivityLaunchUrl(ltiGlobalConfig?.launch_url));
    let ltiHasSecret = $derived(!!ltiGlobalConfig?.oauth_consumer_secret_set);
    let ltiGlobalDirty = $derived(!!ltiGlobalConfig && (
        ltiGlobalForm.consumer_key.trim() !== ltiGlobalConfig.oauth_consumer_key ||
        !!ltiGlobalForm.consumer_secret.trim()
    ));
    let active: AbortController | undefined;
    let timer: ReturnType<typeof setTimeout>;
    let copyTimeout: ReturnType<typeof setTimeout>;
    let copyRevision = 0;

    function start() {
        clearTimeout(timer);
        active?.abort();
        const current = new AbortController();
        active = current;
        timer = setTimeout(() => current.abort(), 20000);
        ltiGlobalError = '';
        return current;
    }

    async function read(afterSave = false) {
        const current = start();
        ltiGlobalSuccess = afterSave;
        ltiGlobalConfig = null;
        showLtiSecret = false;
        ltiGlobalForm = { consumer_key: '', consumer_secret: '' };
        isLoadingLtiGlobal = true;
        try {
            const response = await apiFetch(path, { signal: current.signal, cache: 'no-store' });
            const record = response.ok ? readSettings(await response.json()) : null;
            if (active !== current) return;
            if (!record || current.signal.aborted) throw new Error('Invalid settings response');
            ltiGlobalConfig = record;
            ltiGlobalForm.consumer_key = record.oauth_consumer_key;
        } catch {
            if (active === current) ltiGlobalError = afterSave ? 'refreshFailed' : 'loadFailed';
        } finally {
            if (active === current) {
                clearTimeout(timer);
                active = undefined;
                isLoadingLtiGlobal = false;
            }
        }
    }

    async function saveLtiGlobalConfig() {
        if (saving || isLoadingLtiGlobal || !ltiGlobalConfig || !ltiGlobalDirty) return;
        ltiGlobalSuccess = false;
        const payload = submission(ltiGlobalForm.consumer_key, ltiGlobalForm.consumer_secret);
        if (!payload) {
            ltiGlobalError = ltiGlobalForm.consumer_key.trim() ? 'secretRequired' : 'keyRequired';
            return;
        }
        const current = start();
        saving = true;
        showLtiSecret = false;
        try {
            const response = await apiFetch(path, {
                method: 'PUT', signal: current.signal,
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });
            if (active !== current) return;
            if (response.status === 400 || response.status === 422) {
                ltiGlobalError = 'rejected';
                return;
            }
            const accepted = response.ok && confirmed(await response.json(), payload.oauth_consumer_key);
            if (active !== current) return;
            if (!accepted || current.signal.aborted) throw new Error('Missing confirmation');
            saving = false;
            await read(true);
        } catch {
            if (active === current) ltiGlobalError = 'unconfirmed';
        } finally {
            if (active === current) {
                clearTimeout(timer);
                active = undefined;
                saving = false;
            }
        }
    }

    async function copyToClipboard(text: string, label: string) {
        const revision = ++copyRevision;
        ltiCopied = '';
        clearTimeout(copyTimeout);
        try {
            await navigator.clipboard.writeText(text);
        } catch {
            if (revision !== copyRevision) return;
            const textarea = document.createElement('textarea');
            try {
                textarea.value = text;
                document.body.appendChild(textarea);
                textarea.select();
                if (!document.execCommand('copy')) throw new Error('Clipboard unavailable');
            } catch {
                if (!ltiGlobalError) ltiGlobalError = 'copyFailed';
                return;
            } finally {
                textarea.remove();
            }
        }
        if (revision !== copyRevision) return;
        if (ltiGlobalError === 'copyFailed') ltiGlobalError = '';
        ltiCopied = label;
        copyTimeout = setTimeout(() => { ltiCopied = ''; }, 2000);
    }

    onMount(() => {
        void read();
        return () => {
            active?.abort();
            active = undefined;
            copyRevision++;
            clearTimeout(timer);
            clearTimeout(copyTimeout);
        };
    });
</script>

<!-- Global LTI Settings View -->
<div class="mb-6">
    <h2 class="text-xl font-semibold text-gray-800 mb-2">{$_('admin.courseTool.heading')}</h2>
    <p class="text-sm text-gray-600">
        {$_('admin.courseTool.intro')}
    </p>
</div>

{#if isLoadingLtiGlobal}
    <div class="bg-white overflow-hidden shadow rounded-lg p-8">
        <div class="flex items-center justify-center">
            <div class="inline-block animate-spin rounded-full h-6 w-6 border-b-2 border-brand mr-3"></div>
            <span class="text-gray-500">{$_('admin.courseTool.loading')}</span>
        </div>
    </div>
{:else}
    <!-- Error Message -->
    {#if ltiGlobalError}
        <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
            <strong class="font-bold">{$_('admin.courseTool.error')} </strong>
            <span class="block sm:inline">{$_('admin.courseTool.' + ltiGlobalError)}</span>
            {#if !ltiGlobalConfig || ltiGlobalError === 'unconfirmed'}
                <button type="button" class="ml-2 underline" onclick={() => read()}>
                    {ltiGlobalConfig ? $_('admin.courseTool.discard') : $_('admin.courseTool.retry')}
                </button>
            {/if}
        </div>
    {/if}

    <!-- Success Message -->
    {#if ltiGlobalConfig}
    {#if ltiGlobalSuccess && !ltiGlobalDirty}
        <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded relative" role="alert">
            <strong class="font-bold">{$_('admin.courseTool.success')} </strong>
            <span class="block sm:inline">{$_('admin.courseTool.saved')}</span>
        </div>
    {/if}

    <!-- ===== LMS Setup Information ===== -->
    <div class="bg-white overflow-hidden shadow rounded-lg mb-6">
        <div class="px-4 py-5 sm:p-6">
            <h3 class="text-lg leading-6 font-medium text-gray-900 mb-1">{$_('admin.courseTool.card')}</h3>
            <p class="text-sm text-gray-500 mb-5">{$_('admin.courseTool.instructions')}</p>

            <!-- Launch URL -->
            <div class="mb-5">
                <label for="lti-launch-url" class="block text-sm font-medium text-gray-700 mb-1">{$_('admin.courseTool.url')}</label>
                <div class="flex items-center gap-2">
                    <input
                        id="lti-launch-url"
                        type="text"
                        readonly
                        value={ltiLaunchUrl}
                        class="flex-1 bg-gray-50 border border-gray-300 rounded-md shadow-sm py-2 px-3 text-sm font-mono text-gray-900 cursor-text select-all"
                    >
                    <button
                        type="button"
                        onclick={() => copyToClipboard(ltiLaunchUrl, 'url')}
                        class="inline-flex items-center px-3 py-2 border border-gray-300 rounded-md text-sm font-medium {ltiCopied === 'url' ? 'bg-green-50 text-green-700 border-green-300' : 'bg-white text-gray-700 hover:bg-gray-50'} transition-colors"
                    >
                        {#if ltiCopied === 'url'}
                            <svg class="h-4 w-4 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" /></svg>
                            {$_('admin.courseTool.copied')}
                        {:else}
                            <svg class="h-4 w-4 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                            {$_('admin.courseTool.copy')}
                        {/if}
                    </button>
                </div>
                <p class="mt-1 text-xs text-gray-500">{$_('admin.courseTool.urlHint')}</p>
            </div>

            <!-- Consumer Key (read-only display) -->
            <div class="mb-5">
                <label for="lti-display-key" class="block text-sm font-medium text-gray-700 mb-1">{$_('admin.courseTool.key')}</label>
                <div class="flex items-center gap-2">
                    <input
                        id="lti-display-key"
                        type="text"
                        readonly
                        value={ltiGlobalConfig.oauth_consumer_key || $_('admin.courseTool.notSet')}
                        class="flex-1 bg-gray-50 border border-gray-300 rounded-md shadow-sm py-2 px-3 text-sm font-mono text-gray-900 cursor-text select-all"
                    >
                    <button
                        type="button"
                        onclick={() => copyToClipboard(ltiGlobalConfig?.oauth_consumer_key || '', 'key')}
                        class="inline-flex items-center px-3 py-2 border border-gray-300 rounded-md text-sm font-medium {ltiCopied === 'key' ? 'bg-green-50 text-green-700 border-green-300' : 'bg-white text-gray-700 hover:bg-gray-50'} transition-colors"
                        disabled={!ltiGlobalConfig.oauth_consumer_key}
                    >
                        {#if ltiCopied === 'key'}
                            <svg class="h-4 w-4 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5 13l4 4L19 7" /></svg>
                            {$_('admin.courseTool.copied')}
                        {:else}
                            <svg class="h-4 w-4 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 16H6a2 2 0 01-2-2V6a2 2 0 012-2h8a2 2 0 012 2v2m-6 12h8a2 2 0 002-2v-8a2 2 0 00-2-2h-8a2 2 0 00-2 2v8a2 2 0 002 2z" /></svg>
                            {$_('admin.courseTool.copy')}
                        {/if}
                    </button>
                </div>
            </div>

            <!-- Secret Status (read-only display) -->
            <div>
                <p class="block text-sm font-medium text-gray-700 mb-1">{$_('admin.courseTool.secret')}</p>
                <div class="flex items-center gap-3">
                    {#if ltiHasSecret}
                        <span class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-green-100 text-green-800">
                            <svg class="h-3.5 w-3.5 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" /></svg>
                            {$_('admin.courseTool.configured')} (********)
                        </span>
                    {:else}
                        <span class="inline-flex items-center px-2.5 py-1 rounded-full text-xs font-medium bg-red-100 text-red-800">
                            <svg class="h-3.5 w-3.5 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-2.5L13.732 4c-.77-.833-1.964-.833-2.732 0L4.082 16.5c-.77.833.192 2.5 1.732 2.5z" /></svg>
                            {$_('admin.courseTool.missing')}
                        </span>
                    {/if}
                    <span class="text-xs text-gray-500">
                        {$_('admin.courseTool.source')}: {ltiGlobalConfig.source === 'database' ? $_('admin.courseTool.db') : $_('admin.courseTool.env')}
                        {#if ltiGlobalConfig.updated_at}
                            &middot; {$_('admin.courseTool.updated')} {new Date(ltiGlobalConfig.updated_at * 1000).toLocaleDateString($locale || undefined)}
                        {/if}
                    </span>
                </div>
                <p class="mt-1.5 text-xs text-gray-500">
                    {$_('admin.courseTool.secretHint')}
                </p>
            </div>
        </div>
    </div>

    <!-- ===== Edit Credentials ===== -->
    <div class="bg-white overflow-hidden shadow rounded-lg">
        <div class="px-4 py-5 sm:p-6">
            <h3 class="text-lg leading-6 font-medium text-gray-900 mb-1">{$_('admin.courseTool.edit')}</h3>
            <p class="text-sm text-gray-500 mb-5">
                {$_('admin.courseTool.change')}
            </p>

            <div class="space-y-4">
                <!-- Consumer Key -->
                <div>
                    <label for="lti-global-key" class="block text-sm font-medium text-gray-700">{$_('admin.courseTool.editKey')}</label>
                    <input
                        id="lti-global-key"
                        type="text"
                        bind:value={ltiGlobalForm.consumer_key}
                        disabled={saving}
                        placeholder={$_('admin.courseTool.example')}
                        class="mt-1 block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 focus:outline-none focus:ring-brand focus:border-brand sm:text-sm"
                    >
                    <p class="mt-1 text-xs text-gray-500">{$_('admin.courseTool.keyHint')}</p>
                </div>

                <!-- Consumer Secret -->
                <div>
                    <label for="lti-global-secret" class="block text-sm font-medium text-gray-700">
                        {$_('admin.courseTool.editSecret')}
                    </label>
                    <div class="relative mt-1">
                        <input
                            id="lti-global-secret"
                            type={showLtiSecret && ltiGlobalForm.consumer_secret ? 'text' : 'password'}
                            bind:value={ltiGlobalForm.consumer_secret}
                            disabled={saving}
                            placeholder={$_('admin.courseTool.enter')}
                            autocomplete="new-password"
                            class="block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 {ltiGlobalForm.consumer_secret ? 'pr-10' : ''} focus:outline-none focus:ring-brand focus:border-brand sm:text-sm"
                        >
                        {#if ltiGlobalForm.consumer_secret}
                            <button
                                type="button"
                                disabled={saving}
                                onclick={() => showLtiSecret = !showLtiSecret}
                                class="absolute inset-y-0 right-0 pr-3 flex items-center text-gray-400 hover:text-gray-600"
                                title={showLtiSecret ? $_('admin.courseTool.hide') : $_('admin.courseTool.show')}
                                aria-label={showLtiSecret ? $_('admin.courseTool.hide') : $_('admin.courseTool.show')}
                            >
                                {#if showLtiSecret}
                                    <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21" /></svg>
                                {:else}
                                    <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" /><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" /></svg>
                                {/if}
                            </button>
                        {/if}
                    </div>
                    <p class="mt-1 text-xs text-gray-500">{$_('admin.courseTool.sign')} {$_('admin.courseTool.secretRequired')}</p>
                </div>

                <!-- Action Buttons -->
                <div class="flex items-center pt-4 border-t border-gray-200">
                    <button
                        class="text-white font-semibold py-2 px-4 rounded focus:outline-none focus:shadow-outline transition-colors {ltiGlobalDirty ? 'bg-brand hover:bg-brand-hover' : 'bg-gray-300 cursor-not-allowed'}"
                        onclick={saveLtiGlobalConfig}
                        disabled={saving || !ltiGlobalDirty}
                    >
                        {saving ? $_('admin.courseTool.saving') : $_('admin.courseTool.save')}
                    </button>
                </div>
            </div>
        </div>
    </div>

    <!-- ===== How it works ===== -->
    <div class="mt-6 p-4 bg-blue-50 border-l-4 border-blue-400 rounded">
        <h4 class="text-sm font-semibold text-blue-800 mb-2">{$_('admin.courseTool.how')}</h4>
        <ol class="text-xs text-blue-700 space-y-1.5 list-decimal list-inside">
            <li>{$_('admin.courseTool.create')}</li>
            <li>{$_('admin.courseTool.match')}</li>
            <li>{$_('admin.courseTool.teacher')}</li>
            <li>{$_('admin.courseTool.student')}</li>
        </ol>
    </div>
    {/if}
{/if}
