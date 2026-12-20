import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup, within, waitFor } from '@testing-library/svelte';
import { teamText } from '$lib/utils/teams';
import Teams from './+page.svelte';

const calls = vi.hoisted(() => ({
    listTeams: vi.fn(), createTeam: vi.fn(), joinTeam: vi.fn(), enterTeam: vi.fn(),
    details: vi.fn(), changes: vi.fn(), invitation: vi.fn(), removeMember: vi.fn()
}));
vi.mock('$lib/services/teams', () => ({ ...calls, teamChoices: { set: vi.fn() } }));
vi.mock('$lib/stores/userStore', () => ({ user: { subscribe: (/** @type {Function} */ f) => { f({}); return () => {}; } } }));
vi.mock('$lib/i18n', async () => ({ locale: (await import('svelte/store')).writable('en') }));

const t = teamText('en');
const team = { team_id: 17, role: 'owner', name: 'Differential equations', organization_name: 'University' };
const detail = {
    ...team, invitations: [], members: [{ id: 501, display_name: 'Teacher', kind: 'instructor', role: 'member' }]
};
const overview = { teams: [team], can_create: true };
const failed = new Error('test failure');
const manage = async () => fireEvent.click(await screen.findByRole('button', { name: t.show }));
const alert = async () => within(await screen.findByRole('alert'));

describe('recovering work on the Team page', () => {
    beforeEach(() => {
        vi.resetAllMocks();
        calls.listTeams.mockResolvedValue(overview);
        calls.details.mockResolvedValue(detail);
        calls.changes.mockResolvedValue([]);
    });
    afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

    it('retries the listing when the first load failed', async () => {
        calls.listTeams.mockRejectedValueOnce(failed);
        render(Teams);
        await fireEvent.click((await alert()).getByText(t.retry));
        expect(await screen.findByText(team.name)).toBeInTheDocument();
        expect(calls.listTeams).toHaveBeenCalledTimes(2);
    });

    it('reopens the same Team when details fail', async () => {
        calls.details.mockRejectedValueOnce(failed);
        render(Teams);
        await manage();
        await fireEvent.click((await alert()).getByText(t.retry));
        expect(await screen.findByText(t.people)).toBeInTheDocument();
        expect(calls.details.mock.calls).toEqual([[17], [17]]);
        expect(calls.listTeams).toHaveBeenCalledTimes(1);
    });

    it('retries the requested history page with its original cursor', async () => {
        calls.changes.mockResolvedValueOnce(Array.from({ length: 100 }, (_, i) =>
            ({ id: 200 - i, created_at: 300, event: 'created', display_name: 'Teacher' })))
            .mockRejectedValueOnce(failed)
            .mockResolvedValueOnce([{ id: 79, created_at: 200, event: 'joined', display_name: 'First editor' }]);
        render(Teams);
        await manage();
        await fireEvent.click(await screen.findByText(t.past));
        await fireEvent.click((await alert()).getByText(t.retry));
        expect(await screen.findByText(/First editor/)).toBeInTheDocument();
        expect(calls.changes.mock.calls).toEqual([[17], [17, 101], [17, 101]]);
    });

    it.each(['create', 'join'])('refreshes after a lost %s reply without resending the form', async action => {
        const isCreate = action === 'create';
        const send = isCreate ? calls.createTeam : calls.joinTeam;
        send.mockRejectedValueOnce(failed);
        render(Teams);
        await screen.findByText(team.name);
        const input = screen.getByLabelText(isCreate ? t.name : t.code);
        await fireEvent.input(input, { target: { value: 'sample value' } });
        await fireEvent.click(screen.getByText(isCreate ? t.create : t.accept));
        const message = await alert();
        await fireEvent.click(message.getByText(t.refreshTeam));
        await waitFor(() => expect(calls.listTeams).toHaveBeenCalledTimes(2));
        expect(send).toHaveBeenCalledTimes(1);
        expect(input).toHaveValue('sample value');
    });

    it('keeps a generated code while retrying the following read', async () => {
        calls.details.mockResolvedValueOnce(detail).mockRejectedValueOnce(failed);
        calls.invitation.mockResolvedValue({ code: 'sample-invitation' });
        render(Teams);
        await manage();
        await fireEvent.click(await screen.findByText(t.make));
        await fireEvent.click((await alert()).getByText(t.retry));
        await waitFor(() => expect(calls.details).toHaveBeenCalledTimes(3));
        expect(calls.invitation).toHaveBeenCalledTimes(1);
        expect(screen.getByText('sample-invitation')).toBeInTheDocument();
    });

    it('hides the old code when a replacement is uncertain, then rechecks the invitation', async () => {
        calls.details.mockResolvedValue({ ...detail, invitations: [{ activity_id: 0 }] });
        calls.invitation.mockResolvedValueOnce({ code: 'old-invitation' }).mockRejectedValueOnce(failed);
        render(Teams);
        await manage();
        await fireEvent.click(await screen.findByText(t.rotate));
        await screen.findByText('old-invitation');
        await fireEvent.click(screen.getByText(t.rotate));
        const message = await alert();
        expect(screen.queryByText('old-invitation')).toBeNull();
        await fireEvent.click(message.getByText(t.refreshTeam));
        expect(await screen.findByText(t.live)).toBeInTheDocument();
        expect(calls.details).toHaveBeenCalledTimes(3);
        expect(calls.invitation).toHaveBeenCalledTimes(2);
    });

    it('explains how to copy manually when the clipboard is unavailable', async () => {
        vi.stubGlobal('navigator', { clipboard: { writeText: vi.fn().mockRejectedValue(failed) } });
        calls.invitation.mockResolvedValue({ code: 'sample-invitation' });
        render(Teams);
        await manage();
        await fireEvent.click(await screen.findByText(t.make));
        await fireEvent.click(await screen.findByText(t.copy));
        expect(await screen.findByRole('alert')).toHaveTextContent(t.copyFailed);
        expect(screen.getByText('sample-invitation')).toBeInTheDocument();
        expect(calls.listTeams).toHaveBeenCalledTimes(1);
    });

    it('reconciles an uncertain removal without repeating it', async () => {
        calls.removeMember.mockRejectedValueOnce(failed);
        calls.details.mockResolvedValueOnce(detail).mockResolvedValue({ ...detail, members: [] });
        render(Teams);
        await manage();
        await fireEvent.click(await screen.findByText(t.remove));
        await fireEvent.click((await screen.findAllByText(t.remove))[0]);
        await fireEvent.click((await alert()).getByText(t.refreshTeam));
        await waitFor(() => expect(screen.queryByText('Teacher')).toBeNull());
        expect(calls.removeMember.mock.calls).toEqual([[17, 501]]);
        expect(calls.details).toHaveBeenCalledTimes(2);
    });
});
