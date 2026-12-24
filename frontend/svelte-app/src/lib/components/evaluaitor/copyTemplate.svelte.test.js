import { afterEach, beforeEach, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/svelte';
import { tick } from 'svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import RubricsList from './RubricsList.svelte';

const { request, navigate, token } = vi.hoisted(() => ({
    request: vi.fn(), navigate: vi.fn(), token: vi.fn()
}));
vi.mock('$lib/services/apiClient', () => ({ apiFetch: request }));
vi.mock('$lib/session/team', async () => ({
    activeToken: token,
    teamMember: false, workspace: null
}));
vi.mock('$app/navigation', () => ({ goto: navigate }));

addMessages('en', en);
init({ initialLocale: 'en', fallbackLocale: 'en' });

const source = { id: 5, rubric_id: 'sample', title: 'Geometry', updated_at: 1700000000 };
const normal = { success:true, rubric:{ rubric_id:'private-copy', rubric_data:{ rubricId:'inside' } } };
const copy = () => screen.getByTitle(en.rubrics.actions.createCopy);
const templates = () => screen.getByRole('button',{name:en.rubrics.tabs.templates});
const mine = () => screen.getByRole('button',{name:en.rubrics.tabs.myRubrics});

/** @param {typeof source[]} rows */
function reply(rows) {
    return Response.json({ rubrics:rows, total:rows.length, limit:10, offset:0 });
}

beforeEach(async () => {
    await locale.set('en');
    request.mockReset().mockResolvedValueOnce(reply([])).mockResolvedValueOnce(reply([source]));
    token.mockReturnValue('teacher-one');
    navigate.mockReset();
});

afterEach(cleanup);

async function start() {
    const view = render(RubricsList);
    await fireEvent.click(templates());
    await screen.findByText('Geometry');
    return view;
}

// A render tick alone can precede JSON decoding. For a late reply, wait
// until the service consumed the receipt before ruling out a redirect.
/** @param {(value: Response) => void} finish */
async function finishLateCopy(finish) {
    const response = Response.json(normal);
    const read = vi.spyOn(response, 'json');
    finish(response);
    await vi.waitFor(() => expect(read).toHaveResolvedWith(normal));
    await tick();
}

it('opens the private copy by the saved outer ID, only once', async () => {
    let finish = (_value = Response.json({})) => {};
    request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    await start();
    await fireEvent.click(copy());
    await fireEvent.click(copy());
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(3));
    expect(request).toHaveBeenLastCalledWith('/rubrics/sample/duplicate', expect.objectContaining({method:'POST'}));
    finish(Response.json(normal));
    await vi.waitFor(() => expect(navigate).toHaveBeenCalledWith('/evaluaitor/private-copy?edit=true'));
    expect(navigate).toHaveBeenCalledTimes(1);
});

it.each([
    {success:false, rubric:{rubric_id:'failed'}},
    {success:true, rubric:{id:123}},
    {success:true, rubric:{rubric_id:'  '}},
    {success:true, rubric:{rubric_id:'sample'}},
    {success:true, rubric:{rubric_id:876}}
])('reports an unconfirmed copy %# and never opens a missing ID or the source', async receipt => {
    request.mockResolvedValueOnce(Response.json(receipt)).mockResolvedValueOnce(Response.json(receipt));
    await start();
    await fireEvent.click(copy());
    await screen.findByText(en.rubrics.editor.copyUnconfirmed);
    expect(navigate).not.toHaveBeenCalled();
    expect(request).toHaveBeenCalledTimes(4);
    const numbers = request.mock.calls.slice(2).map(([,options]) => options.headers['Idempotency-Key']);
    expect(numbers[0]).toBeTruthy();
    expect(numbers[1]).toBe(numbers[0]);
});

it('does not redirect a teacher who has returned to My Rubrics', async () => {
    let finish = (_value = Response.json({})) => {};
    request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
        .mockResolvedValueOnce(reply([]));
    await start();
    await fireEvent.click(copy());
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(3));
    await fireEvent.click(mine());
    await finishLateCopy(finish);
    expect(navigate).not.toHaveBeenCalled();
});

it('does not redirect after leaving the rubric page', async () => {
    let finish = (_value = Response.json({})) => {};
    request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    const { unmount } = await start();
    await fireEvent.click(copy());
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(3));
    unmount();
    await finishLateCopy(finish);
    expect(navigate).not.toHaveBeenCalled();
});

it('keeps the teacher on the gallery after a failed POST without silently making another copy', async () => {
    request.mockRejectedValue(new Error('Network failed'));
    await start();
    await fireEvent.click(copy());
    await screen.findByText(en.rubrics.editor.copyUnconfirmed);
    expect(navigate).not.toHaveBeenCalled();
    expect(request).toHaveBeenCalledTimes(4);
    const numbers = request.mock.calls.slice(2).map(([,options]) => options.headers['Idempotency-Key']);
    expect(numbers[0]).toBeTruthy();
    expect(numbers[1]).toBe(numbers[0]);
});

it('does not open a late copy in another workspace', async () => {
    let finish = (_value = Response.json({})) => {};
    request.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    await start();
    await fireEvent.click(copy());
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(3));
    token.mockReturnValue('another-workspace');
    await finishLateCopy(finish);
    expect(navigate).not.toHaveBeenCalled();
});

it('still accepts the earlier top-level copy receipt', async () => {
    request.mockResolvedValueOnce(Response.json({success:true, rubricId:'older-copy'}));
    await start();
    await fireEvent.click(copy());
    await vi.waitFor(() => expect(navigate).toHaveBeenCalledWith('/evaluaitor/older-copy?edit=true'));
});
