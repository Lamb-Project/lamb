import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import AdminDashboard from './AdminDashboard.svelte';
import LtiCreatorSettings from './LtiCreatorSettings.svelte';
import MoodleSettings from './MoodleSettings.svelte';
import { getCreatorSettings, saveCreatorSettings } from '$lib/services/ltiCreatorSettings';
import { getMoodleSettings, configureMoodle } from '$lib/services/moodleService';

vi.mock('$lib/services/ltiCreatorSettings', () => ({
    getCreatorSettings: vi.fn(async () => ({ has_key:false, enabled:false })),
    saveCreatorSettings: vi.fn(), deleteCreatorSettings: vi.fn(),
}));
vi.mock('$lib/services/moodleService', () => ({
    getMoodleSettings: vi.fn(async () => ({
        settings:{ enabled:true, base_url:'https://moodle.example.org', mode:'full', write_groups:[], allow_grade_write:false },
        privacy_notice:'Sample disclosure',
    })),
    configureMoodle: vi.fn(),
}));

for (const [code, messages] of Object.entries({ en, es, ca, eu })) addMessages(code, messages);
init({ fallbackLocale:'en', initialLocale:'en' });

afterEach(() => {
    cleanup();
    vi.clearAllMocks();
});

const numbers = {
    users:{ total:4, enabled:3, disabled:1, creators:2, end_users:2 },
    organizations:{ total:2, active:1, inactive:1 },
    assistants:{ total:6, published:5, unpublished:1 },
    knowledge_bases:{ total:3, shared:1 },
    rubrics:{ total:4, public:2 },
    templates:{ total:5, shared:1 },
};

const captions = {
    en: [
        'LTI Creator Access', 'OAuth Consumer Key', 'Create LTI Key',
        'Enable Moodle connector', 'Allow forum replies and new discussions',
        'Allow reviewed grade proposals to be saved', 'Save organization settings',
        'Quick Actions', 'Manage Users', 'Manage Organizations', 'Refresh Stats',
    ],
    ca: [
        'Accés a Creator per LTI', 'Clau de consumidor OAuth', 'Crea la clau LTI',
        'Activa el connector de Moodle', 'Permet respondre als fòrums i iniciar debats',
        'Permet desar les propostes de qualificació revisades', 'Desa la configuració de l’organització',
        'Accions ràpides', 'Gestiona els usuaris', 'Gestiona les organitzacions', 'Actualitza les estadístiques',
    ],
    es: [
        'Acceso a Creator por LTI', 'Clave de consumidor OAuth', 'Crear clave LTI',
        'Activar el conector de Moodle', 'Permitir respuestas en foros y nuevos debates',
        'Permitir guardar las propuestas de calificación revisadas', 'Guardar la configuración de la organización',
        'Acciones rápidas', 'Gestionar usuarios', 'Gestionar organizaciones', 'Actualizar estadísticas',
    ],
    eu: [
        'Creator-era LTI bidez sartzea', 'OAuth kontsumitzailearen gakoa', 'Sortu LTI gakoa',
        'Gaitu Moodle konektorea', 'Baimendu foroetan erantzutea eta eztabaida berriak hastea',
        'Baimendu berrikusitako kalifikazio-proposamenak gordetzea', 'Gorde erakundearen ezarpenak',
        'Ekintza azkarrak', 'Kudeatu erabiltzaileak', 'Kudeatu erakundeak', 'Eguneratu estatistikak',
    ],
};

for (const [language, labels] of Object.entries(captions)) {
    const [access, key, create, enable, forum, grade, save, actions, users, organizations, refresh] = labels;

    it('keeps unsaved LTI fields when switching to ' + language, async () => {
        await locale.set('en');
        render(LtiCreatorSettings);
        const field = await screen.findByLabelText(captions.en[1]);
        await fireEvent.input(field, { target:{ value:'test-school' } });
        await locale.set(language);
        expect(screen.getByRole('heading', { name:access })).toBeVisible();
        expect(screen.getByLabelText(key)).toHaveValue('test-school');
        expect(screen.getByRole('button', { name:create })).toBeEnabled();
        expect(getCreatorSettings).toHaveBeenCalledTimes(1);
        expect(saveCreatorSettings).not.toHaveBeenCalled();
    });

    it('keeps the two Moodle permissions independent in ' + language, async () => {
        await locale.set('en');
        render(MoodleSettings);
        await fireEvent.click(await screen.findByLabelText(captions.en[4]));
        await locale.set(language);
        expect(screen.getByLabelText(enable)).toBeChecked();
        expect(screen.getByLabelText(forum)).toBeChecked();
        expect(screen.getByLabelText(grade)).not.toBeChecked();
        expect(screen.getByRole('button', { name:save })).toBeEnabled();
        expect(screen.getByText('Sample disclosure')).toBeVisible();
        expect(getMoodleSettings).toHaveBeenCalledTimes(1);
        expect(configureMoodle).not.toHaveBeenCalled();
    });

    it('preserves the platform dashboard actions in ' + language, async () => {
        const onRefresh = vi.fn(), onShowUsers = vi.fn(), onShowOrganizations = vi.fn();
        await locale.set(language);
        render(AdminDashboard, { systemStats:numbers, onRefresh, onShowUsers, onShowOrganizations });
        expect(screen.getByRole('heading', { name:actions })).toBeVisible();
        for (const name of [users, organizations, refresh]) {
            await fireEvent.click(screen.getByRole('button', { name }));
        }
        for (const action of [onShowUsers, onShowOrganizations, onRefresh]) expect(action).toHaveBeenCalledTimes(1);
    });
}

it('keeps an LTI validation message in the selected language without sending the form again', async () => {
    await locale.set('en');
    render(LtiCreatorSettings);
    await fireEvent.input(await screen.findByLabelText(captions.en[1]), { target:{ value:'test-school' } });
    await fireEvent.click(screen.getByRole('button', { name:captions.en[2] }));
    expect(await screen.findByRole('alert')).toHaveTextContent(en.ltiCreatorSettings.required);
    await locale.set('eu');
    expect(screen.getByRole('alert')).toHaveTextContent(eu.ltiCreatorSettings.required);
    expect(screen.getByLabelText(captions.eu[1])).toHaveValue('test-school');
    expect(saveCreatorSettings).not.toHaveBeenCalled();
});

it('keeps the LTI secret hidden while the field labels change', async () => {
    await locale.set('ca');
    render(LtiCreatorSettings);
    await fireEvent.input(await screen.findByLabelText(ca.ltiCreatorSettings.secretLabel),
        { target:{ value:'sample draft' } });
    await locale.set('es');
    const field = screen.getByLabelText(es.ltiCreatorSettings.secretLabel);
    expect(field).toHaveAttribute('type', 'password');
    expect(field).toHaveValue('sample draft');
    expect(screen.getByRole('button', { name:es.ltiCreatorSettings.show })).toBeVisible();
    expect(saveCreatorSettings).not.toHaveBeenCalled();
});

it('translates a confirmed Moodle save without resubmitting or replacing the school disclosure', async () => {
    await locale.set('en');
    render(MoodleSettings);
    await fireEvent.click(await screen.findByRole('button', { name:captions.en[6] }));
    expect(await screen.findByRole('status')).toHaveTextContent(en.moodleSettings.saved);
    await locale.set('ca');
    expect(screen.getByRole('status')).toHaveTextContent(ca.moodleSettings.saved);
    expect(screen.getByText('Sample disclosure')).toBeVisible();
    expect(configureMoodle).toHaveBeenCalledTimes(1);
});

it('updates singular and plural dashboard counts on a language change', async () => {
    await locale.set('en');
    render(AdminDashboard, { systemStats:numbers });
    expect(screen.getByText('1 draft')).toBeVisible();
    expect(screen.getByText('2 creators')).toBeVisible();
    await locale.set('ca');
    expect(screen.getByText('1 esborrany')).toBeVisible();
    expect(screen.getByText('2 creadors')).toBeVisible();
    expect(screen.getByText('1 activa')).toBeVisible();
    expect(screen.getByText('5 publicats')).toBeVisible();
});
