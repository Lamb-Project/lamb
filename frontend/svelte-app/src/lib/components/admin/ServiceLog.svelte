<script lang="ts">
    import { locale } from 'svelte-i18n';
    import { apiJson } from '$lib/services/apiClient';

    let { site = false, orgSlug = null }: {site?: boolean; orgSlug?: string | null} = $props();
    const labels = {
        en: {
            title: 'Service log', span: 'Failures in the last 30 days', load: 'Loading…', refresh: 'Refresh',
            failed: 'Could not load service history.', empty: 'No failures recorded.',
            note: 'Failures of the same kind are grouped by hour. Times are local to this browser.',
            prev: 'Previous', next: 'Next', last: 'Last seen', count: 'Occurrences',
            service: {knowledge: 'Knowledge base', retrieval: 'Assistant retrieval', model: 'Model', connector: 'Connector or plugin'},
            reason: {configuration: 'Check the organization settings', credentials: 'Access refused. Check service credentials.', rate_limit: 'Request limit reached',
                connection: 'Connection failed. Check the service address.', timeout: 'Timed out', unavailable: 'Service unavailable', unexpected: 'Unexpected service response'}
        },
        ca: {
            title: 'Registre de serveis', span: 'Errors dels darrers 30 dies', load: 'S’està carregant…', refresh: 'Actualitza',
            failed: 'No s’ha pogut carregar el registre de serveis.', empty: 'No hi ha errors registrats.',
            note: 'Els errors del mateix tipus s’agrupen per hora. Les hores es mostren en el fus horari del navegador.',
            prev: 'Anterior', next: 'Següent', last: 'Últim error', count: 'Nombre d’errors',
            service: {knowledge: 'Base de coneixement', retrieval: 'Recuperació de l’assistent', model: 'Model', connector: 'Connector o complement'},
            reason: {configuration: 'Revisa la configuració de l’organització', credentials: 'Accés denegat. Revisa les credencials del servei.', rate_limit: 'S’ha assolit el límit de peticions',
                connection: 'Ha fallat la connexió. Revisa l’adreça del servei.', timeout: 'S’ha esgotat el temps d’espera', unavailable: 'Servei no disponible', unexpected: 'Resposta inesperada del servei'}
        },
        es: {
            title: 'Registro de servicios', span: 'Errores de los últimos 30 días', load: 'Cargando…', refresh: 'Actualizar',
            failed: 'No se pudo cargar el registro de servicios.', empty: 'No hay errores registrados.',
            note: 'Los errores del mismo tipo se agrupan por hora. La hora se muestra en la zona horaria del navegador.',
            prev: 'Anterior', next: 'Siguiente', last: 'Último error', count: 'Número de errores',
            service: {knowledge: 'Base de conocimiento', retrieval: 'Recuperación del asistente', model: 'Modelo', connector: 'Conector o complemento'},
            reason: {configuration: 'Revisa la configuración de la organización', credentials: 'Acceso denegado. Revisa las credenciales del servicio.', rate_limit: 'Límite de peticiones alcanzado',
                connection: 'Error de conexión. Revisa la dirección del servicio.', timeout: 'Tiempo de espera agotado', unavailable: 'Servicio no disponible', unexpected: 'Respuesta inesperada del servicio'}
        },
        eu: {
            title: 'Zerbitzuen erregistroa', span: 'Azken 30 egunetako erroreak', load: 'Kargatzen…', refresh: 'Eguneratu',
            failed: 'Ezin izan da zerbitzuen erregistroa kargatu.', empty: 'Ez dago errorerik erregistratuta.',
            note: 'Mota bereko erroreak orduka biltzen dira. Nabigatzailearen ordu-eremua erabiltzen da.',
            prev: 'Aurrekoa', next: 'Hurrengoa', last: 'Azken errorea', count: 'Errore kopurua',
            service: {knowledge: 'Ezagutza-basea', retrieval: 'Laguntzailearen bilaketa', model: 'Eredua', connector: 'Konektorea edo osagarria'},
            reason: {configuration: 'Berrikusi erakundearen ezarpenak', credentials: 'Sarbidea ukatuta. Egiaztatu zerbitzuaren kredentzialak.', rate_limit: 'Eskaeren mugara iritsi da',
                connection: 'Konexioak huts egin du. Egiaztatu zerbitzuaren helbidea.', timeout: 'Itxaronaldia agortu da', unavailable: 'Zerbitzua ez dago erabilgarri', unexpected: 'Ustekabeko erantzuna'}
        }
    };
    type Row = {
        organization: string; slug: string; service: keyof typeof labels.en.service;
        reason: keyof typeof labels.en.reason; last_seen: number; occurrences: number;
    };
    type Page = { items: Row[]; total: number; occurrences: number };
    const t = $derived(labels[($locale || 'en') as keyof typeof labels] ?? labels.en);
    const date = $derived(new Intl.DateTimeFormat($locale || 'en', {dateStyle:'medium',timeStyle:'short'}));
    const uid = $props.id();
    const limit = 10;
    let data = $state<Page | null>(null);
    let offset = $state(0);
    let open = $state(false);
    let loading = $state(false);
    let failed = $state(false);
    let attempt = $state(0);

    $effect(() => {
        const path = site ? '/admin/service-log' : '/admin/org-admin/service-log';
        const params = new URLSearchParams({limit: String(limit), offset: String(offset)});
        if (!site && orgSlug) params.set('org', orgSlug);
        // A refresh or a page change retires the previous request, including late replies.
        void attempt;
        const controller = new AbortController();
        failed = false;
        loading = true;
        data = null;
        apiJson(path + '?' + params, {signal: controller.signal}).then(response => {
            if (controller.signal.aborted) return;
            if (!response || !Array.isArray(response.items) || !Number.isInteger(response.occurrences)) {
                throw new Error('Invalid service log');
            }
            if (offset > 0 && !response.items.length) offset = 0;
            else data = response;
        }).catch(() => {
            if (!controller.signal.aborted) failed = true;
        }).finally(() => {
            if (!controller.signal.aborted) loading = false;
        });
        return () => controller.abort();
    });
</script>

<section class:warning={data && data.occurrences > 0} data-service-log aria-label={t.title}>
    <header>
        <button class="toggle" type="button" aria-expanded={open} aria-controls={uid} onclick={() => open = !open}>
            <span aria-hidden="true">{open ? '▾' : '▸'}</span> {t.title}
        </button>
        <span aria-live="polite">
            {#if failed}{t.failed}
            {:else if loading}{t.load}
            {:else if data}{t.span} <strong>{data.occurrences}</strong>
            {/if}
        </span>
        <button type="button" disabled={loading} onclick={() => { offset = 0; attempt++; }}>{t.refresh}</button>
    </header>
    <div id={uid} hidden={!open}>
        {#if data}
            {#if data.items.length}
                <p>{t.note}</p>
                <ol start={offset + 1}>
                    {#each data.items as row}
                        <li>
                            <div>
                                {#if site}<span class="org">{row.organization} ({row.slug})</span>{/if}
                                <strong>{t.service[row.service]}</strong>
                                <span>{t.reason[row.reason] || t.reason.unexpected}</span>
                            </div>
                            <div class="count">
                                <span>{t.count} <strong>{row.occurrences}</strong></span>
                                <span>{t.last} <time datetime={new Date(row.last_seen * 1000).toISOString()}>{date.format(row.last_seen * 1000)}</time></span>
                            </div>
                        </li>
                    {/each}
                </ol>
                {#if data.total > limit}
                    <footer>
                        <button type="button" disabled={!offset} onclick={() => offset -= limit}>{t.prev}</button>
                        <span>{offset + 1}–{offset + data.items.length} / {data.total}</span>
                        <button type="button" disabled={offset + limit >= data.total} onclick={() => offset += limit}>{t.next}</button>
                    </footer>
                {/if}
            {:else}<p>{t.empty}</p>{/if}
        {/if}
    </div>
</section>

<style>
    section { color: #23384e; background: white; border: 1px solid #d6e0e9; margin-bottom: 1.25rem; border-radius: .55rem; font-size: .9rem; }
    header, footer, li { display: flex; flex-wrap: wrap; align-items: center; gap: .55rem 1rem; padding: .8rem 1rem; }
    header > span { flex: 1 1 12rem; }
    header { background: #f3f7fb; border-radius: .55rem; }
    .warning header { background: #fff3da; color: #744009; }
    p { margin: .85rem 1rem; }
    li { border-top: 1px solid #d6e0e9; justify-content: space-between; overflow-wrap: anywhere; }
    li > div { display: grid; gap: .15rem; min-width: 0; }
    li > div:first-child { flex: 1 1 16rem; }
    .org, .count { color: #495c72; font-size: .85rem; }
    footer { border-top: 1px solid #d6e0e9; justify-content: center; }
    button { font-weight: 600; padding: .35rem; color: #125583; }
    .toggle { color: inherit; }
    button:enabled:hover { text-decoration: underline; }
    button:disabled { opacity: .5; }
</style>
