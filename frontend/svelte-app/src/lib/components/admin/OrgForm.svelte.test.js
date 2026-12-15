import '@testing-library/jest-dom/vitest';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { setupI18n, locale, waitLocale } from '$lib/i18n';
import OrgForm from './OrgForm.svelte';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), isAxiosError: () => false }));
vi.mock('axios', () => ({ default: api }));
vi.mock('$lib/config', () => ({ getApiUrl: (/** @type {string} */ path) => path }));
beforeEach(() => {
    api.get.mockResolvedValue({ data: [
        { id: 5, name: 'Teacher', email: 'teacher@example.invalid', role: 'member' },
        { id: 9, name: 'Site admin', email: 'root@example.invalid', role: 'admin' }
    ] });
    api.post.mockResolvedValue({ data: { id: 18 } });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

/** @param {string} language */
async function openForm(language) {
    setupI18n();
    await locale.set(language);
    await waitLocale();
    const { container } = render(OrgForm, { isOpen:true, localeLoaded:true, getAuthToken: () => 'fixture' });
    await screen.findByRole('option', { name: /Teacher/ });
    expect(screen.queryByRole('option', { name: /Site admin/ })).not.toBeInTheDocument();
    /** @param {string} selector */
    function element(selector) {
        const node = container.querySelector(selector);
        if (!node) throw new Error('Missing ' + selector);
        return node;
    }
    await fireEvent.input(element('#org_name'), { target: { value:'Science' } });
    await fireEvent.input(element('#org_slug'), { target: { value:'campus-science' } });
    return element;
}

for (const [language, catalog] of Object.entries({ en, es, ca, eu })) {
    it(`explains transfers and only offers controls the server saves in ${language}`, async () => {
        const element = await openForm(language);
        const labels = catalog.admin.newOrganization;
        expect(screen.getByText(labels.handover)).toBeInTheDocument();
        expect(screen.getByText(labels.copyHint)).toBeInTheDocument();
        expect(screen.getAllByRole('checkbox')).toHaveLength(2);
        expect(screen.getByRole('checkbox', { name: labels.copy })).toBeChecked();
        await fireEvent.click(screen.getByRole('checkbox', { name: labels.enable }));
        await fireEvent.input(element('#signup_key'), { target:{ value:'-badvalue' } });
        await fireEvent.submit(element('form'));
        expect(api.post).not.toHaveBeenCalled();
        expect(screen.getByRole('alert')).toHaveTextContent(labels.keyHint);
        await fireEvent.input(element('#signup_key'), { target:{ value:'campus-crest_3' } });
        await fireEvent.change(element('#admin_user'), { target: { value:'5' } });
        await fireEvent.submit(element('form'));
        expect(api.post.mock.calls[0][1]).toEqual({
            slug:'campus-science', name:'Science', signup_enabled:true, signup_key:'campus-crest_3',
            admin_user_id:5, use_system_baseline:true
        });
    });
}

it('can leave the admin unassigned and opt out of credential copying or signup', async () => {
    const element = await openForm('en');
    await fireEvent.click(element('input[name=use_system_baseline]'));
    await fireEvent.submit(element('form'));
    expect(api.post.mock.calls[0][1]).toEqual({
        slug:'campus-science', name:'Science', signup_enabled:false, signup_key:null,
        admin_user_id:null, use_system_baseline:false
    });
});
