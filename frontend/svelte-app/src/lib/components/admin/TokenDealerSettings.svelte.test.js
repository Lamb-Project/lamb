import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import TokenDealerSettings from './TokenDealerSettings.svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import { tick } from 'svelte';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import { getTokenDealerSettings, saveTokenDealerSettings, getTokenDealerUsage } from '$lib/services/tokenDealerService';

for (const [code, messages] of Object.entries({ en, ca, es, eu })) addMessages(code, messages);
init({ fallbackLocale: 'en', initialLocale: 'en' });
afterEach(async () => {
    await locale.set('en');
    vi.clearAllMocks();
});

vi.mock('$lib/services/tokenDealerService', () => ({
    getTokenDealerSettings: vi.fn(async () => ({ settings: {
        enabled: true, policy: 'per_student', models: ['model'], teacher_allowances: {},
        slot_minutes: 10, timezone: 'UTC'
    }})),
    saveTokenDealerSettings: vi.fn(),
    getTokenDealerUsage: vi.fn(async () => ({ teachers: [{
        name: 'Teacher', email: 'test@example.invalid', activities: [
            { name: 'Lab', students: 3, used: 400, refused: 2, override: 'auto' }
        ]
    }]}))
}));

it('explains which email counts and describes logged failures without guessing their cause', async () => {
    render(TokenDealerSettings);
    expect(await screen.findByText(/An email exception applies/)).toBeInTheDocument();
    expect(await screen.findByText(/2 failed/)).toBeInTheDocument();
    expect(screen.getByText(/including provider errors/)).toBeInTheDocument();
    expect(screen.queryByText(/2 refused/)).not.toBeInTheDocument();
});

it('keeps unsaved limits, notice and policy while changing language and saves only the expected values', async () => {
    const saved = await getTokenDealerSettings(null);
    vi.mocked(saveTokenDealerSettings).mockResolvedValueOnce(saved);
    const { container } = render(TokenDealerSettings);
    const check = await screen.findByRole('radio', { name: /Shared pool per activity/ });
    await fireEvent.click(check);
    await fireEvent.input(screen.getByLabelText(/Default allowance/), { target: { value: '8000' } });
    await fireEvent.input(screen.getByLabelText(/How long usage/), { target: { value: 'For the semester.' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Add exception' }));
    await fireEvent.input(screen.getByLabelText('Teacher email'), { target: { value: 'a@example.invalid' } });
    await fireEvent.input(screen.getByLabelText('Tokens'), { target: { value: '2000' } });
    await locale.set('es');
    await tick();
    expect(screen.getByRole('radio', { name: /Fondo común por actividad/ })).toBeChecked();
    expect(screen.getByLabelText('Correo electrónico del docente')).toHaveValue('a@example.invalid');
    expect(container.querySelector('[name="proxy_admin_key"]')).toBeNull();
    const margin = screen.getByRole('spinbutton', {name: /Minutos de acceso del alumnado/});
    expect(margin).toHaveValue(15);
    await fireEvent.input(margin, { target: { value: '0' } });
    expect(saveTokenDealerSettings).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByRole('button', { name: 'Guardar la configuración de acceso a los modelos de lenguaje' }));
    expect(saveTokenDealerSettings).toHaveBeenCalledTimes(1);
    expect(saveTokenDealerSettings).toHaveBeenCalledWith({
        enabled:true, policy:'pool', teacher_allowance_tokens:8000, teacher_allowances:{'a@example.invalid':2000},
        models:['model'], slot_minutes:10, margin_minutes:0, timezone:'UTC', notice_retention:'For the semester.', notice_contact:'',
    }, null);
    expect(await screen.findByRole('status')).toHaveTextContent(/Se ha guardado/);
    await locale.set('ca');
    await tick();
    expect(screen.getByRole('status')).toHaveTextContent(/S’ha desat/);
    expect(screen.getByTestId('existing-activities-note')).toHaveTextContent(/L’activitat existent/);
});

it('keeps the previous report on refresh failure and explains it in the chosen language', async () => {
    await locale.set('eu');
    render(TokenDealerSettings);
    await screen.findByText('Erabilera irakasleka');
    vi.mocked(getTokenDealerUsage).mockRejectedValueOnce(new Error('not available'));
    await fireEvent.click(screen.getByRole('button', { name: 'Freskatu erabilera-datuak' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/Azken txosten erabilgarria/);
    expect(screen.getByText('Erabilera irakasleka')).toBeInTheDocument();
    expect(saveTokenDealerSettings).not.toHaveBeenCalled();
});

it('translates a failed settings load without repeating the request', async () => {
    vi.mocked(getTokenDealerSettings).mockRejectedValueOnce(new Error());
    render(TokenDealerSettings);
    expect(await screen.findByRole('alert')).toHaveTextContent(en.modelAccess.access.loadError);
    await locale.set('ca');
    await tick();
    expect(screen.getByRole('alert')).toHaveTextContent(ca.modelAccess.access.loadError);
    expect(getTokenDealerSettings).toHaveBeenCalledTimes(1);
    expect(getTokenDealerUsage).not.toHaveBeenCalled();
});

it('keeps the proxy key blank and explains saved deployment addresses in the admin language', async () => {
    const data = await getTokenDealerSettings(null);
    const settings = { ...data.settings, can_edit_infrastructure:true, proxy_admin_key_set:true,
        proxy_url:'https://proxy.example.invalid', public_url:'https://public.example.invalid/v1',
        proxy_configured:true, infrastructure_from_environment:{ proxy_url:true, public_url:true } };
    vi.mocked(getTokenDealerSettings).mockResolvedValueOnce({ settings, proxy_status:'reachable' });
    vi.mocked(saveTokenDealerSettings).mockResolvedValueOnce({ settings, proxy_status:'reachable' });
    render(TokenDealerSettings, { org:'course' });
    await screen.findByText('Connected and reachable');
    await locale.set('ca');
    await tick();
    const t = ca.modelAccess.access;
    expect(screen.getByTestId('proxy-status')).toHaveTextContent(t.connected);
    expect(screen.getByLabelText(t.proxyUrl)).toHaveValue(settings.proxy_url);
    expect(screen.getByLabelText(t.publicUrl)).toHaveValue(settings.public_url);
    const secret = screen.getByLabelText(t.key);
    expect(secret).toHaveAttribute('type', 'password');
    expect(secret).toHaveAttribute('placeholder', t.keySet);
    expect(secret).toHaveValue('');
    expect(saveTokenDealerSettings).not.toHaveBeenCalled();
    await fireEvent.click(screen.getByRole('button', { name:t.save }));
    expect(await screen.findByRole('status')).toHaveTextContent(t.pinned);
    expect(saveTokenDealerSettings).toHaveBeenCalledWith(expect.objectContaining({
        proxy_url:settings.proxy_url, public_url:settings.public_url, proxy_admin_key:''
    }), 'course');
});
