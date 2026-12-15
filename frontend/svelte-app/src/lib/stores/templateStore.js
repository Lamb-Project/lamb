/** Only the picker callback crosses components. Each list owns its pages. */
import { writable } from 'svelte/store';

/** @typedef {import('./templatePager.svelte').PromptTemplate} PromptTemplate */
/** @type {((template: PromptTemplate) => void) | null} */
let onApply = null;
export const templateSelectModalOpen = writable(false);

/** @param {(template: PromptTemplate) => void} callback */
export function openTemplateSelectModal(callback) {
    onApply = callback;
    templateSelectModalOpen.set(true);
}

export function closeTemplateSelectModal() {
    onApply = null;
    templateSelectModalOpen.set(false);
}

/** @param {PromptTemplate} template */
export function selectTemplateFromModal(template) {
    const callback = onApply;
    closeTemplateSelectModal();
    callback?.(template);
}

// Session changes must discard a reference to the previous assistant form.
export const resetTemplateStore = closeTemplateSelectModal;
