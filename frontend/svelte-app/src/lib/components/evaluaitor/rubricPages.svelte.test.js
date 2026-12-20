import { afterEach, beforeEach, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import ca from '$lib/locales/ca.json';
import RubricsList from './RubricsList.svelte';

const { request, role } = vi.hoisted(() => ({ request: vi.fn(), role: { member: false, support: false } }));
vi.mock('$lib/services/apiClient', () => ({ apiFetch: request }));
vi.mock('$lib/session/team', async () => ({
    activeToken: () => 'teacher-one',
    get teamMember() { return role.member; },
    get workspace() { return role.support ? { support: true } : null; }
}));
vi.mock('$app/navigation', () => ({ goto: vi.fn() }));

addMessages('en', en);
addMessages('ca', ca);
init({ initialLocale: 'en', fallbackLocale: 'en' });

function page(total = 125, offset = 0, name = 'Task', limit = 10) {
    const length = Math.max(0, Math.min(limit, total - offset));
    const rubrics = Array.from({ length }, (_, i) => ({
        id: offset + i + 1,
        rubric_id: 'item-' + (offset + i),
        title: name + ' ' + (offset + i),
        updated_at: 1700000000
    }));
    return { rubrics, total, limit, offset };
}

const answer = (value = page()) => Response.json(value);
const lastRead = () => new URL(request.mock.lastCall?.[0], 'https://school.invalid');
/** @param {string} name */
const click = name => fireEvent.click(screen.getByRole('button', { name }));
const search = () => screen.getByPlaceholderText(en.rubrics.searchPlaceholder);
const wait = async () => { await vi.advanceTimersByTimeAsync(500); await tick(); };

beforeEach(async () => {
    await locale.set('en');
    request.mockReset();
    role.member = role.support = false;
    vi.useFakeTimers();
});

afterEach(() => {
    cleanup();
    vi.useRealTimers();
});

it('requests the last page using the server total, then searches the entire list once', async () => {
    request.mockResolvedValueOnce(answer()).mockResolvedValueOnce(answer(page(125, 120)))
        .mockResolvedValueOnce(answer(page(1, 0, 'Late task')));
    render(RubricsList);
    await wait();
    expect(lastRead().searchParams.get('limit')).toBe('10');
    expect(screen.getByText('Page 1 of 13 · 125 rubrics')).toBeTruthy();
    await click('Last page');
    await wait();
    expect(lastRead().searchParams.get('offset')).toBe('120');
    expect(screen.getByText('Task 124')).toBeTruthy();
    const box = search();
    box.focus();
    await fireEvent.input(box, { target:{value:'gè'} });
    await fireEvent.input(box, { target:{value:'gènere %_'} });
    expect(request).toHaveBeenCalledTimes(2);
    await wait();
    expect(request).toHaveBeenCalledTimes(3);
    expect(lastRead().searchParams.get('search')).toBe('gènere %_');
    expect(lastRead().searchParams.get('offset')).toBe('0');
    expect(screen.getByText('Late task 0')).toBeTruthy();
    expect(document.activeElement).toBe(box);
});

it('cancels the debounce when switching tabs and ignores a late result from the owner', async () => {
    let finish = (_value = answer()) => {};
    request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
        .mockResolvedValueOnce(answer(page(2, 0, 'Shared')));
    render(RubricsList);
    await fireEvent.input(search(), {target:{value:'Draft'}});
    await click('Templates');
    await wait();
    expect(lastRead().pathname).toBe('/rubrics/public');
    expect(lastRead().searchParams.has('search')).toBe(false);
    finish(answer(page(2, 0, 'Mine')));
    await wait();
    expect(screen.queryByText('Mine 0')).toBeNull();
    expect(screen.getByText('Shared 0')).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(2);
});

it('refetches the last available page when the requested page disappears', async () => {
    request.mockResolvedValueOnce(answer(page(21)))
        .mockResolvedValueOnce(answer(page(20, 20)))
        .mockResolvedValueOnce(answer(page(20, 10)));
    render(RubricsList);
    await wait();
    await click('Last page');
    await wait();
    expect(lastRead().searchParams.get('offset')).toBe('10');
    expect(screen.getByText('Task 19')).toBeTruthy();
    expect(screen.getByText('Page 2 of 2 · 20 rubrics')).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(3);
});

it.each([
    null,
    { ...page(0), rubrics: {} },
    { ...page(0), total: '0' },
    { ...page(0), total: -1 },
    page(5, 5),
    { ...page(1), rubrics: [null] },
    { ...page(1), rubrics: [{}] },
    { ...page(2), rubrics: [page(1).rubrics[0], page(1).rubrics[0]] },
    { ...page(1), total: 0 },
    { ...page(0), total: 8 }
])('keeps invalid list reply %# separate from a real empty result and retries', async bad => {
    await locale.set('ca');
    request.mockResolvedValueOnce(Response.json(bad)).mockResolvedValueOnce(answer(page(0)));
    render(RubricsList);
    await wait();
    expect(screen.queryByText(ca.rubrics.noRubrics)).toBeNull();
    expect(screen.getByRole('alert').textContent).toContain(ca.assistants.form.rubric.error);
    await click(ca.common.retry);
    await wait();
    expect(screen.getByText(ca.rubrics.noRubrics)).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(2);
});

it('cancels the pending search on teardown', async () => {
    request.mockResolvedValueOnce(answer());
    const {unmount} = render(RubricsList);
    await wait();
    await fireEvent.input(search(), {target:{value:'no longer relevant'}});
    unmount();
    await wait();
    expect(request).toHaveBeenCalledTimes(1);
});

it('drops results arriving during a new debounce and preserves focus across a retry', async () => {
    let finish = (_value = answer()) => {};
    request.mockResolvedValueOnce(answer())
        .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
        .mockRejectedValueOnce(new Error('Network failed'))
        .mockResolvedValueOnce(answer(page(2, 0, 'Recovered')));
    render(RubricsList);
    await wait();
    const box = search();
    await fireEvent.input(box, {target:{value:'one'}});
    await wait();
    await fireEvent.input(box, {target:{value:'two'}});
    const oldRequest = request.mock.calls[1][1];
    expect(oldRequest.signal.aborted).toBe(true);
    finish(answer(page(1, 0, 'Outdated')));
    await tick();
    await tick();
    expect(screen.queryByText('Outdated 0')).toBeNull();
    await wait();
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(search()).toBe(box);
    await click(en.common.retry);
    await wait();
    expect(lastRead().searchParams.get('search')).toBe('two');
    expect(screen.getByText('Recovered 0')).toBeTruthy();
});

it('maps the name sort to the server and resets the page when changing page size', async () => {
    request.mockResolvedValueOnce(answer())
        .mockResolvedValueOnce(answer(page(125, 10)))
        .mockResolvedValueOnce(answer())
        .mockResolvedValueOnce(answer(page(125, 0, 'Large', 25)));
    render(RubricsList);
    await wait();
    await click('Next page');
    await wait();
    expect(lastRead().searchParams.get('offset')).toBe('10');
    await fireEvent.change(screen.getByRole('combobox', {name:'Sort by'}), {target:{value:'name'}});
    await wait();
    expect(lastRead().searchParams.get('offset')).toBe('0');
    expect(lastRead().searchParams.get('sort_by')).toBe('name');
    await fireEvent.change(screen.getByRole('combobox', {name:/per page/i}), {target:{value:'25'}});
    await wait();
    expect(lastRead().searchParams.get('limit')).toBe('25');
    expect(lastRead().searchParams.get('offset')).toBe('0');
    expect(screen.getByText('Large 24')).toBeTruthy();
});

it.each([
    { support: true, member: false },
    { support: false, member: true },
    { support: false, member: false }
])('keeps rubric reads and restricts writes for support $support, member $member', async access => {
    Object.assign(role, access);
    request.mockResolvedValueOnce(answer(page(1)));
    render(RubricsList);
    await wait();
    expect(screen.getByText('Task 0')).toBeInTheDocument();
    expect(screen.getByTitle(en.rubrics.actions.view)).toBeInTheDocument();
    expect(screen.getByTitle(en.rubrics.actions.export)).toBeInTheDocument();
    expect(!!screen.queryByTitle(en.rubrics.actions.edit)).toBe(!access.support);
    expect(!!screen.queryByTitle(en.rubrics.actions.delete)).toBe(!access.support);
    expect(!!screen.queryByTitle(en.rubrics.actions.makePublic)).toBe(!access.support && !access.member);
});
