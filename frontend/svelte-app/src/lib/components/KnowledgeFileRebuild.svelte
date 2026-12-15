<script lang="ts">
    import { locale } from 'svelte-i18n';
    import { apiFetch } from '$lib/services/apiClient';

    type Settings = { expected_revision: string; chunk_size: number; chunk_overlap: number; splitter_type: string };
    type SourceFile = { id: string; filename: string; status: string; rebuild?: Settings | null };
    let { kbId, file, onSaved }: { kbId: string; file: SourceFile; onSaved: () => void } = $props();
    const labels = {
        en: {
            title: 'Rebuild passages', save: 'Rebuild', cancel: 'Cancel', busy: 'Rebuilding…',
            hint: 'Use the stored original to replace the passages in this file. Your embedding provider may charge for processing the text again.',
            size: 'Chunk size', overlap: 'Overlap', splitter: 'Split by', recursive: 'Text structure', character: 'Paragraphs', token: 'Tokens',
            invalid: 'Overlap must be smaller than the chunk size.',
            changed: 'The file has changed or is being rebuilt. Reload the files before trying again.',
            failed: 'Could not confirm the rebuild. Reload the files and check the result before retrying.'
        },
        ca: {
            title: 'Regenera els fragments', save: 'Regenera', cancel: 'Cancel·la', busy: 'S’estan regenerant els fragments…',
            hint: 'Es reemplaçaran els fragments a partir del fitxer original desat. El proveïdor de vectors pot cobrar per tornar a processar el text.',
            size: 'Mida del fragment', overlap: 'Solapament', splitter: 'Divideix per', recursive: 'Estructura del text', character: 'Paràgrafs', token: 'Tòkens',
            invalid: 'El solapament ha de ser inferior a la mida del fragment.',
            changed: 'El fitxer ha canviat o ja s’està processant. Torna a carregar els fitxers abans de repetir-ho.',
            failed: 'No s’ha pogut confirmar el canvi. Torna a carregar els fitxers i comprova el resultat abans de repetir-ho.'
        },
        es: {
            title: 'Regenerar fragmentos', save: 'Regenerar', cancel: 'Cancelar', busy: 'Regenerando fragmentos…',
            hint: 'Se sustituirán los fragmentos a partir del archivo original guardado. El proveedor de vectores puede cobrar por volver a procesar el texto.',
            size: 'Tamaño del fragmento', overlap: 'Solapamiento', splitter: 'Dividir por', recursive: 'Estructura del texto', character: 'Párrafos', token: 'Tokens',
            invalid: 'El solapamiento debe ser menor que el tamaño del fragmento.',
            changed: 'El archivo ha cambiado o ya se está procesando. Vuelve a cargar los archivos antes de intentarlo de nuevo.',
            failed: 'No se pudo confirmar el cambio. Vuelve a cargar los archivos y comprueba el resultado antes de repetirlo.'
        },
        eu: {
            title: 'Sortu pasarteak berriro', save: 'Sortu berriro', cancel: 'Utzi', busy: 'Pasarteak sortzen…',
            hint: 'Gordetako jatorrizko fitxategia erabiliko da pasarteak ordezkatzeko. Bektoreen hornitzaileak testua berriz prozesatzeagatik kobra dezake.',
            size: 'Pasartearen tamaina', overlap: 'Gainjartzea', splitter: 'Banatzeko irizpidea', recursive: 'Testuaren egitura', character: 'Paragrafoak', token: 'Tokenak',
            invalid: 'Gainjartzeak pasartearen tamaina baino txikiagoa izan behar du.',
            changed: 'Fitxategia aldatu egin da edo prozesatzen ari da. Kargatu berriro fitxategiak berriz saiatu aurretik.',
            failed: 'Ezin izan da aldaketa baieztatu. Kargatu berriro fitxategiak eta egiaztatu emaitza berriz saiatu aurretik.'
        }
    };
    const t = $derived(labels[($locale || 'en') as keyof typeof labels] || labels.en);
    const uid = $props.id();
    let dialog = $state<HTMLDialogElement>();
    let settings = $state<Settings>();
    let saving = $state(false);
    let error = $state('');
    const invalid = $derived(!settings || settings.chunk_overlap >= settings.chunk_size);

    function open() {
        if (!file.rebuild) return;
        error = '';
        settings = { ...file.rebuild };
        dialog?.showModal();
    }

    async function rebuild(event: SubmitEvent) {
        event.preventDefault();
        if (saving || invalid || !settings) return;
        saving = true;
        error = '';
        try {
            const response = await apiFetch(`/knowledgebases/kb/${encodeURIComponent(kbId)}/files/${encodeURIComponent(file.id)}/rebuild`, {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(settings)
            });
            if (!response.ok) {
                error = response.status === 409 ? t.changed : t.failed;
                return;
            }
            const result = await response.json();
            if (String(result.file_id) !== String(file.id) || !Number.isInteger(result.document_count) || result.document_count < 1) {
                error = t.failed;
                return;
            }
            dialog?.close();
            onSaved();
        } catch {
            error = t.failed;
        } finally {
            saving = false;
        }
    }
</script>

{#if file.status === 'completed' && file.rebuild}
    <button type="button" class="edit" data-rebuild-file={file.id} onclick={open}>{t.title}</button>
    <dialog bind:this={dialog} aria-labelledby={uid} aria-describedby={uid + '-hint'} oncancel={e => { if (saving) e.preventDefault(); }}>
        {#if settings}
            <form onsubmit={rebuild}>
                <h2 id={uid}>{t.title}</h2>
                <p class="filename">{file.filename}</p>
                <p id={uid + '-hint'}>{t.hint}</p>
                <fieldset disabled={saving}>
                    <label>{t.splitter}
                        <select bind:value={settings.splitter_type}>
                            <option value="RecursiveCharacterTextSplitter">{t.recursive}</option>
                            <option value="CharacterTextSplitter">{t.character}</option>
                            <option value="TokenTextSplitter">{t.token}</option>
                        </select>
                    </label>
                    <div class="numbers">
                        <label>{t.size}
                            <input type="number" required min="64" max="65536" step="1" bind:value={settings.chunk_size} />
                        </label>
                        <label>{t.overlap}
                            <input type="number" required min="0" max="65535" step="1" bind:value={settings.chunk_overlap} />
                        </label>
                    </div>
                </fieldset>
                {#if invalid || error}<p role="alert">{invalid ? t.invalid : error}</p>{/if}
                <footer>
                    <button type="button" disabled={saving} onclick={() => dialog?.close()}>{t.cancel}</button>
                    <button type="submit" class="save" disabled={saving || invalid}>{saving ? t.busy : t.save}</button>
                </footer>
            </form>
        {/if}
    </dialog>
{/if}

<style>
    .edit { color: #15598a; margin-right: .9rem; }
    .edit:hover { text-decoration: underline; }
    dialog { margin: auto; padding: 1.4rem; width: min(94vw, 31rem); max-height: 90dvh; border: 0; border-radius: .75rem; background: white; text-align: left; color: #172f46; white-space: normal; font-size: .95rem; }
    dialog::backdrop { background: rgb(13 35 52 / 48%); }
    h2 { font-size: 1.25rem; font-weight: 650; }
    .filename { overflow-wrap: anywhere; color: #475569; }
    .numbers { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .75rem; }
    label { display: block; margin-top: .9rem; }
    input, select { display: block; width: 100%; margin-top: .4rem; border-radius: .4rem; padding: .6rem; border: 1px solid #64748b; font: inherit; }
    p { font-weight: 400; line-height: 1.5; margin-top: .5rem; }
    [role='alert'] { color: #991b1b; }
    footer { display: flex; justify-content: flex-end; gap: .6rem; margin-top: 1.25rem; flex-wrap: wrap; }
    footer button { padding: .5rem .85rem; border-radius: .4rem; border: 1px solid #94a3b8; }
    .save { background: #185e8c; color: white; border-color: #185e8c; }
    button:disabled { opacity: .6; cursor: default; }
</style>
