<script lang="ts">
    import { onMount, tick } from 'svelte';
    import { locale } from 'svelte-i18n';
    import { speechServices, type SpeechService, SpeechError, recordingFormat, transcribe } from '$lib/services/transcription';
    import { transcriptionText } from '$lib/utils/transcriptionText';

    const t = $derived(transcriptionText($locale));
    const languages = ['ca', 'eu', 'es', 'en', 'fr', 'gl', 'de', 'it', 'pt', 'ar', 'zh', 'ja'];
    const languageNames = $derived(new Intl.DisplayNames([$locale || 'en'], {type:'language'}));
    let choices = $state<SpeechService[]>([]);
    let selected = $state('');
    let language = $state('');
    let file = $state<File | null>(null);
    let result = $state('');
    let finished = $state(false);
    let loading = $state(true);
    let working = $state(false);
    let message = $state<keyof ReturnType<typeof transcriptionText> | null>(null);
    let output = $state<HTMLTextAreaElement>();
    let active: AbortController | null = null;
    const service = $derived(choices.find(item => item.id === selected));

    async function load() {
        active?.abort();
        const controller = active = new AbortController();
        choices = [];
        selected = '';
        file = null;
        message = null;
        loading = true;
        try {
            const rows = await speechServices(controller.signal);
            if (controller.signal.aborted) return;
            choices = rows;
            if (rows.length === 1) selected = rows[0].id;
        } catch {
            if (!controller.signal.aborted) message = 'unavailable';
        } finally {
            if (!controller.signal.aborted) loading = false;
        }
    }

    onMount(() => {
        void load();
        return () => { active?.abort(); };
    });

    function selectFile(next?: File) {
        file = null;
        message = null;
        if (!next || !service) return;
        if (!service.formats.includes(recordingFormat(next)) || !next.size) message = 'invalid';
        else if (next.size > service.max_bytes) message = 'size';
        else file = next;
    }

    function failure(error: unknown): keyof ReturnType<typeof transcriptionText> {
        if (error instanceof SpeechError) {
            switch (error.status) {
                case 400: case 415: return 'invalid';
                case 413: return 'size';
                case 404: case 409: return 'stale';
                case 422: return 'empty';
                case 429: return 'busy';
                case 504: return 'timeout';
            }
        }
        return 'failure';
    }

    async function send(event: SubmitEvent) {
        event.preventDefault();
        if (working || !file || !service || message === 'stale') return;
        const controller = active = new AbortController();
        working = true;
        message = null;
        try {
            const text = await transcribe(service, file, language, controller.signal);
            if (controller.signal.aborted) return;
            result = text;
            file = null;
            finished = true;
            await tick();
            output?.focus();
        } catch (error) {
            if (!controller.signal.aborted) message = failure(error);
        } finally {
            if (!controller.signal.aborted) working = false;
        }
    }

    function stop() {
        active?.abort();
        working = false;
        message = 'stopped';
    }

    function reset() {
        result = '';
        message = null;
        finished = false;
        void load();
    }

    async function copy() {
        try {
            await navigator.clipboard.writeText(result);
            message = 'copied';
        } catch {
            output?.select();
            message = 'copyError';
        }
    }

    function download() {
        const uri = URL.createObjectURL(new Blob([result], {type:'text/plain;charset=utf-8'}));
        const link = document.createElement('a');
        link.href = uri;
        link.download = 'transcript.txt';
        link.click();
        setTimeout(() => URL.revokeObjectURL(uri), 1000);
    }
</script>

<svelte:head><title>{t.title} · LAMB</title></svelte:head>

<section class="speech" data-transcription aria-labelledby="transcription-title">
    <h1 id="transcription-title">{t.title}</h1>
    <p>{t.subtitle}</p>
    {#if loading}
        <p role="status">{t.loading}</p>
    {:else if finished}
        <div class="surface">
            <label for="transcript">{t.result}</label>
            <p id="save-note">{t.hint}</p>
            <textarea id="transcript" bind:this={output} bind:value={result} rows="14" aria-describedby="save-note"
                oninput={() => message = null} spellcheck="false"></textarea>
            <div class="actions">
                <button class="primary" onclick={download} disabled={!result}>{t.download}</button>
                <button onclick={copy} disabled={!result}>{t.copy}</button>
                <button onclick={reset}>{t.reset}</button>
            </div>
            {#if message}<p role="status">{t[message]}</p>{/if}
        </div>
    {:else if !choices.length}
        <p role="status">{t.unavailable}</p>
        <button onclick={load}>{t.retry}</button>
    {:else}
        <form class="surface" onsubmit={send}>
            <fieldset disabled={working}>
                <label for="speech-provider">{t.provider}</label>
                <select id="speech-provider" bind:value={selected} required onchange={() => selectFile()}>
                    <option value="" disabled>{t.choose}</option>
                    {#each choices as item}
                        <option value={item.id}>{item.label}</option>
                    {/each}
                </select>
                {#if service}
                    <div class="destination">
                        <p>{t.destination} <strong>{service.destination}</strong> {service.model || ''}</p>
                        <p>{t.privacy}</p>
                    </div>
                    <label for="recording">{t.audio}</label>
                    <p id="limits">{service.formats.map(v => v.toUpperCase()).join(' · ')} · ≤ {service.max_bytes / 1_000_000} MB</p>
                    {#key selected}
                        <input id="recording" type="file" required aria-describedby="limits"
                            accept={service.formats.map(v => '.' + v).join(',')}
                            onchange={e => selectFile(e.currentTarget.files?.[0])} />
                    {/key}
                    <label for="spoken-language">{t.language}</label>
                    <select id="spoken-language" bind:value={language}>
                        <option value="">{t.auto}</option>
                        {#each languages as code}<option value={code}>{languageNames.of(code) || code}</option>{/each}
                    </select>
                {/if}
            </fieldset>
            {#if message}
                <p role="alert">{t[message]}</p>
                {#if message === 'stale'}<button type="button" onclick={load}>{t.retry}</button>{/if}
            {/if}
            <div class="actions">
                {#if working}
                    <p role="status">{t.processing}</p>
                    <button type="button" onclick={stop}>{t.waiting}</button>
                {:else}
                    <button type="submit" class="primary" disabled={!file || !service || message === 'stale'}>{t.submit}</button>
                {/if}
            </div>
        </form>
    {/if}
</section>

<style>
    .speech { max-width: 46rem; margin: 0 auto; padding: 1.25rem 1rem; color: #19374e; overflow-wrap: anywhere; }
    h1 { font-size: clamp(1.55rem,4vw,2rem); font-weight: 700; }
    p { margin: .35rem 0 .75rem; line-height: 1.5; }
    .surface { margin-top: 1.5rem; border-radius: .75rem; background: white; border: 1px solid #d5dfe6; padding: clamp(1rem, 3vw, 2rem); }
    .destination { margin: 1.25rem 0; padding: .5rem 1rem; background: #edf5fb; border-left: .25rem solid #216b9b; font-size: .9rem; }
    fieldset { min-width: 0; }
    label { display: block; font-weight: 600; margin-bottom: .35rem; }
    select, input, textarea { display: block; padding: .65rem; border: 1px solid #8195a3; color: #123048; border-radius: .35rem; width: 100%; margin-bottom: 1rem; }
    textarea { line-height: 1.55; resize: vertical; }
    button { padding: .65rem .95rem; border-radius: .4rem; border: 1px solid #8da6b6; background: white; font-weight: 600; }
    button.primary { background: #155c8b; color: white; }
    button:disabled { opacity: .56; }
    button:enabled:hover { text-decoration: underline; }
    [role='alert'] { color: #982019; }
    .actions { display: flex; flex-wrap: wrap; align-items: center; gap: .75rem; }
</style>
