<script>
    // Outside sites and uploads in the student chat (access design of 13 December 2026, decisions 19, 20, 26, 33, 34).
    import { _, locale } from '$lib/i18n';
    import { user } from '$lib/stores/userStore';
    import { getMedia, setMedia, setSiteMedia } from '$lib/services/mediaService';
    import { mediaText } from '$lib/utils/mediaText';
    let { orgSlug = null } = $props();
    const text = $derived(mediaText($locale));
    const MB = 1024 * 1024;
    const systemAdmin = $derived($user.data?.role === 'admin');
    let loaded = $state(false), saving = $state(false), saved = $state(''), error = $state('');
    let extra = $state(''), uploads = $state(false), limit = $state(''), siteLimit = $state(2);
    /** @type {string[]} */
    let siteSites = $state([]);
    let siteList = $state(''), siteLimitInput = $state('2');
    let creators = $state(false), effective = $state(2), ceiling = $state('50');
    /** @param {string} value */
    const lines = value => value.split(/[\s,]+/).map(item => item.trim()).filter(Boolean);
    /** @param {number} value */
    const megabytes = value => value / MB;
    /** @param {string} value */
    function bytes(value) {
        const number = Number(String(value).replace(',', '.'));
        return Number.isFinite(number) && number > 0 && number <= 50 ? Math.round(number * MB) : null;
    }
    /** @param {import('$lib/services/mediaService').MediaSettings} settings */
    function show(settings) {
        extra = (settings.extra_sites || []).join('\n');
        uploads = settings.uploads_enabled === true;
        creators = settings.creator_uploads_enabled === true;
        effective = Number(megabytes(settings.effective_upload_limit_bytes || 2 * MB).toPrecision(4));
        ceiling = String(megabytes(settings.max_upload_bytes || 50 * MB));
        limit = settings.upload_limit_bytes ? String(megabytes(settings.upload_limit_bytes)) : '';
        siteSites = settings.site_sites || [];
        siteLimit = megabytes(settings.site_upload_limit_bytes || 2 * MB);
        siteList = siteSites.join('\n');
        siteLimitInput = String(siteLimit);
    }
    /** @param {unknown} e */
    const problem = e => (e instanceof Error && e.message && !e.message.startsWith('[object') ? e.message : text.error);
    $effect(() => {
        const slug = orgSlug;
        loaded = false; error = '';
        getMedia(slug).then(settings => { show(settings); loaded = true; }).catch(() => { error = text.error; });
    });
    async function save() {
        saved = ''; error = '';
        const own = limit.trim() ? bytes(limit) : null;
        if (limit.trim() && own === null) { error = text.badLimit; return; }
        saving = true;
        try { show(await setMedia(orgSlug, { extra_sites: lines(extra), uploads_enabled: uploads, creator_uploads_enabled: creators, upload_limit_bytes: own })); saved = 'organization'; }
        catch (e) { error = problem(e); }
        finally { saving = false; }
    }
    async function saveSite() {
        saved = ''; error = '';
        const site = bytes(siteLimitInput);
        const cap = bytes(ceiling);
        if (site === null || cap === null) { error = text.badLimit; return; }
        saving = true;
        try { await setSiteMedia({ sites: lines(siteList), upload_limit_bytes: site, max_upload_bytes: cap }); show(await getMedia(orgSlug)); saved = 'site'; }
        catch (e) { error = problem(e); }
        finally { saving = false; }
    }
</script>

<div class="bg-white overflow-hidden shadow rounded-lg mb-6" data-org-media>
    <div class="px-4 py-5 sm:p-6">
        <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{text.title}</h3>
        {#if error}<p class="mb-3 text-red-700" role="alert">{error}</p>{/if}
        <p class="text-sm text-gray-700">{text.siteList} <strong>{siteSites.join(', ')}</strong></p>
        <label for="org-media-extra" class="mt-4 block text-sm font-medium text-gray-900">{text.extra}</label>
        <textarea id="org-media-extra" rows="3" bind:value={extra} disabled={!loaded}
                  class="mt-1 block w-full border border-gray-300 rounded-md p-2 font-mono text-sm"></textarea>
        <div class="mt-4 flex items-center">
            <input id="org-media-uploads" type="checkbox" bind:checked={uploads} disabled={!loaded}
                   class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded">
            <label for="org-media-uploads" class="ml-2 block text-sm text-gray-900">{text.uploads}</label>
        </div>
        <label class="mt-3 flex items-center gap-2 text-sm text-gray-900">
            <input id="org-media-creators" type="checkbox" bind:checked={creators} disabled={!loaded}
                   class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded" />
            {$_('chatFiles.creator')}
        </label>
        <p class="mt-1 text-sm text-gray-500">{text.uploadsHint}</p>
        <label for="org-media-limit" class="mt-4 block text-sm font-medium text-gray-900">{text.limit.replace('{n}', String(siteLimit))}</label>
        <input id="org-media-limit" type="text" inputmode="decimal" bind:value={limit} disabled={!loaded}
               class="mt-1 block w-40 border border-gray-300 rounded-md p-2 text-sm">
        <p class="mt-1 text-xs text-gray-600">{$_('chatFiles.effective', {values:{n:effective}})}</p>
        <button onclick={save} disabled={!loaded || saving}
                class="mt-4 bg-brand hover:bg-brand-hover text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline">{text.save}</button>
        {#if saved === 'organization'}<span class="ml-3 text-sm text-green-700" role="status">{text.saved}</span>{/if}

        {#if systemAdmin}
            <h4 class="mt-8 text-base font-medium text-gray-900">{text.siteTitle}</h4>
            <label for="site-media-sites" class="mt-3 block text-sm font-medium text-gray-900">{text.siteSites}</label>
            <textarea id="site-media-sites" rows="5" bind:value={siteList} disabled={!loaded}
                      class="mt-1 block w-full border border-gray-300 rounded-md p-2 font-mono text-sm"></textarea>
            <label for="site-media-limit" class="mt-4 block text-sm font-medium text-gray-900">{text.siteLimit}</label>
            <input id="site-media-limit" type="text" inputmode="decimal" bind:value={siteLimitInput} disabled={!loaded}
                   class="mt-1 block w-40 border border-gray-300 rounded-md p-2 text-sm">
            <label for="site-media-ceiling" class="mt-4 block text-sm font-medium text-gray-900">{$_('chatFiles.ceiling')}</label>
            <input id="site-media-ceiling" type="text" inputmode="decimal" bind:value={ceiling} disabled={!loaded}
                   class="mt-1 block w-40 border border-gray-300 rounded-md p-2 text-sm">
            <button onclick={saveSite} disabled={!loaded || saving}
                    class="mt-4 bg-brand hover:bg-brand-hover text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline">{text.save}</button>
            {#if saved === 'site'}<span class="ml-3 text-sm text-green-700" role="status">{text.saved}</span>{/if}
        {/if}
    </div>
</div>
