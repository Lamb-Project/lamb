<script lang="ts">
    import { locale } from 'svelte-i18n';
    import { apiFetch } from '$lib/services/apiClient';

    type SourceFile = { id: string; filename: string; citation?: string; document_count: number; status: string };
    let { kbId, file, onSaved }: { kbId: string; file: SourceFile; onSaved: (value: string) => void } = $props();
    const labels = {
        en: {
            edit: 'Edit citation', title: 'Citation', cancel: 'Cancel', save: 'Save citation', saving: 'Saving…',
            hint: 'Applies to all passages in this file. Leave it empty to clear the citation. The text and embeddings stay the same.',
            changed: 'The file changed or some passages are missing. Reload the files before editing.',
            failed: 'Could not confirm the update. Reload the files before trying again.'
        },
        es: {
            edit: 'Editar cita', title: 'Cita', cancel: 'Cancelar', save: 'Guardar cita', saving: 'Guardando…',
            hint: 'Se aplica a todos los fragmentos del archivo. Deja el campo vacío para borrar la cita. Se conservan el texto y los vectores.',
            changed: 'El archivo ha cambiado o faltan fragmentos. Vuelve a cargar los archivos antes de editar.',
            failed: 'No se pudo confirmar la actualización. Vuelve a cargar los archivos antes de intentarlo de nuevo.'
        },
        ca: {
            edit: 'Edita la citació', title: 'Citació', cancel: 'Cancel·la', save: 'Desa la citació', saving: 'S’està desant…',
            hint: 'S’aplica a tots els fragments del fitxer. Deixa el camp buit per esborrar la citació. Es conserven el text i els vectors.',
            changed: 'El fitxer ha canviat o hi falten fragments. Torna a carregar els fitxers abans d’editar.',
            failed: 'No s’ha pogut confirmar el canvi. Torna a carregar els fitxers abans de tornar-ho a provar.'
        },
        eu: {
            edit: 'Editatu aipamena', title: 'Aipamena', cancel: 'Utzi', save: 'Gorde aipamena', saving: 'Gordetzen…',
            hint: 'Fitxategiko pasarte guztiei aplikatzen zaie. Utzi eremua hutsik aipamena ezabatzeko. Testua eta bektoreak bere horretan mantentzen dira.',
            changed: 'Fitxategia aldatu da edo pasarte batzuk falta dira. Kargatu berriro fitxategiak editatu aurretik.',
            failed: 'Ezin izan da aldaketa baieztatu. Kargatu berriro fitxategiak berriz saiatu aurretik.'
        }
    };
    const t = $derived(labels[($locale || 'en') as keyof typeof labels] || labels.en);
    const uid = $props.id();
    let dialog = $state<HTMLDialogElement>();
    let saving = $state(false);
    let error = $state('');
    let citation = $state('');
    let original = $state('');

    function open() {
        error = '';
        original = citation = file.citation ?? '';
        dialog?.showModal();
    }

    async function save(event: SubmitEvent) {
        event.preventDefault();
        if (saving || citation.trim() === original) return;
        error = '';
        saving = true;
        try {
            const response = await apiFetch(`/knowledgebases/kb/${encodeURIComponent(kbId)}/files/${encodeURIComponent(file.id)}/metadata`, {
                method: 'PATCH', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ citation: citation.trim(), expected_citation: original })
            });
            if (!response.ok) {
                error = response.status === 409 ? t.changed : t.failed;
                return;
            }
            const result = await response.json();
            if (String(result.file_id) !== String(file.id) || String(result.collection_id) !== kbId || result.citation !== citation.trim()) {
                error = t.failed;
                return;
            }
            onSaved(result.citation);
            dialog?.close();
        } catch {
            error = t.failed;
        } finally {
            saving = false;
        }
    }
</script>

{#if file.status === 'completed' && file.document_count > 0}
    <button type="button" class="edit" data-edit-citation={file.id} onclick={open}>{t.edit}</button>
    <dialog bind:this={dialog} aria-labelledby={uid} oncancel={e => { if (saving) e.preventDefault(); }}>
        <form onsubmit={save}>
            <h2 id={uid}>{t.edit}</h2>
            <p class="filename">{file.filename}</p>
            <label>{t.title}
                <textarea maxlength="2000" rows="4" bind:value={citation} disabled={saving} aria-describedby={uid + '-hint'}></textarea>
            </label>
            <p id={uid + '-hint'}>{t.hint}</p>
            {#if error}<p role="alert">{error}</p>{/if}
            <footer>
                <button type="button" disabled={saving} onclick={() => dialog?.close()}>{t.cancel}</button>
                <button type="submit" class="save" disabled={saving || citation.trim() === original}>{saving ? t.saving : t.save}</button>
            </footer>
        </form>
    </dialog>
{/if}

<style>
    .edit { color: #15598a; margin-right: .9rem; }
    .edit:hover { text-decoration: underline; }
    dialog { margin: auto; padding: 1.4rem; width: min(94vw, 31rem); max-height: 90dvh; border: 0; border-radius: .75rem; background: white; text-align: left; color: #172f46; white-space: normal; font-size: .95rem; }
    dialog::backdrop { background: rgb(13 35 52 / 48%); }
    h2 { font-size: 1.25rem; font-weight: 650; }
    .filename { overflow-wrap: anywhere; color: #475569; margin-bottom: 1.1rem; }
    textarea { display: block; width: 100%; margin: .4rem 0; border-radius: .4rem; padding: .6rem; border: 1px solid #64748b; font: inherit; }
    p { font-weight: 400; line-height: 1.5; margin-top: .5rem; }
    [role='alert'] { color: #991b1b; }
    footer { display: flex; justify-content: flex-end; gap: .6rem; margin-top: 1.25rem; flex-wrap: wrap; }
    footer button { padding: .5rem .85rem; border-radius: .4rem; border: 1px solid #94a3b8; }
    .save { background: #185e8c; color: white; border-color: #185e8c; }
    button:disabled { opacity: .6; cursor: default; }
</style>
