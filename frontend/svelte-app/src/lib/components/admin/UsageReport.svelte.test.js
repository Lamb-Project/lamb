import { afterEach, expect, it, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import UsageReport from './UsageReport.svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import { tick } from 'svelte';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import es from '$lib/locales/es.json';
import eu from '$lib/locales/eu.json';
import { usageCsv } from './usageCsv.js';

for (const [code, messages] of Object.entries({ en, ca, es, eu })) addMessages(code, messages);
init({ fallbackLocale: 'en', initialLocale: 'en' });
afterEach(async () => {
    await locale.set('en');
    vi.clearAllMocks();
});

function example() {
    const model = { name:'  =fixture', ok:2, failed:1, input:10, output:20, used:30, estimated_usd:'0.000123' };
    const stats = { ...model, pending:7, used:37, models:[model], estimated_usd:null };
    const activity = { ...stats, id:4, name:'Lab "A", part two', status:'archived' };
    const course = { ...stats, ref:4, name:'\t+Course', activities:[activity], grouped:true };
    return { ...stats, courses:[course], teachers:[] };
}

it('shows missing cost separately from an explicitly priced activity and explains pending tokens', async () => {
    render(UsageReport,{usage:example()});
    expect(screen.getByText('All activities')).toBeInTheDocument();
    expect(screen.getByText(/7 tokens from retired keys/)).toBeInTheDocument();
    await fireEvent.click(screen.getByText(/\+Course/));
    expect(screen.getByText(/part two.*archived/)).toBeVisible();
    expect(screen.getAllByText('Unavailable').length).toBeGreaterThan(1);
    expect(screen.getAllByText('$0.000123')).toHaveLength(2);
});

it('exports one row per model plus the unmatched balance and neutralizes spreadsheet text', () => {
    const rows = usageCsv(example().courses).trim().split('\r\n');
    expect(rows).toHaveLength(3);
    expect(rows[1]).toContain(`"' +Course","4","Lab ""A"", part two","archived","logged","'  =fixture"`);
    expect(rows[1]).toMatch(/"30","0.000123"$/);
    expect(rows[2]).toContain('"pending","","","","","","7","7",""');
    for (const field of ['@name','-one','+one','＝text','\u200b=control','\n=text']) {
        const { courses } = example();
        courses[0].name = field;
        expect(usageCsv(courses).split('\r\n')[1].startsWith(`"4","'`)).toBe(true);
    }
});

it('keeps unused activities and avoids a second total in the file', () => {
    const { courses } = example();
    const [a] = courses[0].activities;
    a.models = [];
    a.pending = 0;
    const rows = usageCsv(courses).trim().split('\r\n');
    expect(rows).toHaveLength(2);
    expect(rows[1]).toContain('"empty","","0","0","0","0","0","0","0"');
});

it('reports a download error without losing the visible report', async () => {
    render(UsageReport,{usage:example()});
    vi.stubGlobal('URL', {createObjectURL() { throw new Error('test'); }});
    try {
        await fireEvent.click(screen.getByRole('button', {name:/Download usage/}));
        expect(screen.getByRole('alert')).toHaveTextContent(/Could not create/);
        expect(screen.getByText('All activities')).toBeInTheDocument();
    } finally {
        vi.unstubAllGlobals();
    }
});

it.each([
    ['es', 'Total del curso', 'archivada', 'No disponible'],
    ['ca', 'Total del curs', 'arxivada', 'No disponible'],
    ['eu', 'Ikastaroa guztira', 'artxibatuta', 'Ez dago eskuragarri'],
])('preserves the small charge and export precision when switching to %s', async (code, total, archive, missing) => {
    const usage = example();
    const before = usageCsv(usage.courses);
    render(UsageReport, { usage });
    await fireEvent.click(screen.getByText(/\+Course/));
    await locale.set(code);
    await tick();
    expect(screen.getByText(total)).toBeVisible();
    expect(screen.getByText(new RegExp('part two.*' + archive))).toBeVisible();
    expect(screen.getAllByText('0,000123 USD')).toHaveLength(2);
    expect(screen.getAllByText(missing).length).toBeGreaterThan(1);
    expect(usageCsv(usage.courses)).toEqual(before);
});
