import { afterEach, describe, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';
import {
    openTemplateSelectModal, closeTemplateSelectModal, selectTemplateFromModal,
    templateSelectModalOpen, resetTemplateStore
} from './templateStore';

const item = {
    id: 8, name: 'Course', description: null, owner_name: null, updated_at: 1700000000,
    system_prompt: 'Guide', prompt_template: '{user_input}', is_owner: true, is_shared: false
};

afterEach(resetTemplateStore);

describe('template picker lifetime', () => {
    it('applies exactly once and closes before updating the form', () => {
        const callback = vi.fn(() => expect(get(templateSelectModalOpen)).toBe(false));
        openTemplateSelectModal(callback);
        expect(get(templateSelectModalOpen)).toBe(true);
        selectTemplateFromModal(item);
        selectTemplateFromModal(item);
        expect(callback).toHaveBeenCalledExactlyOnceWith(item);
    });

    it.each([closeTemplateSelectModal, resetTemplateStore])('forgets closed or previous sessions', close => {
        const callback = vi.fn();
        openTemplateSelectModal(callback);
        close();
        expect(get(templateSelectModalOpen)).toBe(false);
        selectTemplateFromModal(item);
        expect(callback).not.toHaveBeenCalled();
    });

    it('a change of form replaces the previous callback', () => {
        const previous = vi.fn();
        const current = vi.fn();
        openTemplateSelectModal(previous);
        openTemplateSelectModal(current);
        selectTemplateFromModal(item);
        expect(previous).not.toHaveBeenCalled();
        expect(current).toHaveBeenCalledExactlyOnceWith(item);
    });
});
