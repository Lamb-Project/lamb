import '@testing-library/jest-dom/vitest';
import { expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/svelte';
import { initI18n, locale, waitLocale } from '$lib/i18n.js';
import Setup from './+page.svelte';

vi.mock('$app/stores', async () => {
  const { writable } = await import('svelte/store');
  return { page: writable({ url: new URL('http://localhost/m/chat/setup?token=launch') }) };
});

it('requires a deliberate choice of Team and sends no assistants or grading options', async () => {
  initI18n();
  await locale.set('en');
  await waitLocale();
  const api = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => ({
    modules: [{ name: 'teams', display_name: 'Gen AI Workshop', requires_assistants: false }],
    org_modules: { 9: ['teams'] }, org_names: { 9: 'Campus' }, orgs_with_assistants: { 9: [] },
    org_teams: { 9: [{ id: 42, name: 'Textbooks' }, { id: 43, name: 'Maps' }] },
    modules_fields: { teams: [] }, creator_access: []
  }) }).mockResolvedValueOnce({ ok: true, json: async () => ({}) });
  vi.stubGlobal('fetch', api);
  const { container } = render(Setup);
  const select = await screen.findByRole('combobox', { name: 'Choose a Team' });
  const button = container.querySelector('button[type="submit"]');
  if (!(button instanceof HTMLButtonElement)) throw new Error('Missing setup button');
  expect(button).toBeDisabled();
  await fireEvent.change(select, { target: { value: '43' } });
  expect(screen.getByText(/Instructors who open this activity join the Team/)).toBeVisible();
  expect(button).toBeEnabled();
  await fireEvent.click(button);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({
    token: 'launch', activity_type: 'teams', team_id: 43, organization_id: '9', assistant_ids: []
  });
  vi.unstubAllGlobals();
});

it('offers a co-owner without an account only the Team, already chosen', async () => {
  initI18n();
  await locale.set('en');
  await waitLocale();
  const tutor = { id: 5, name: '42_tutor', access_type: 'owned' };
  const info = {
    modules: [{ name: 'chat', display_name: 'Chat', requires_assistants: true }],
    org_modules: { 9: ['chat'] }, org_names: { 9: 'Campus' }, orgs_with_assistants: { 9: [tutor] },
    org_teams: { 9: [{ id: 42, name: 'Atlas' }] }, team_assistants: { 42: [tutor] }, team_only: [9],
    modules_fields: { chat: [] }, creator_access: [], can_add_organization: true
  };
  const api = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => info })
    .mockResolvedValueOnce({ ok: true, json: async () => ({}) });
  vi.stubGlobal('fetch', api);
  const { container, unmount } = render(Setup);
  const select = await screen.findByRole('combobox', { name: 'Choose a Team' });
  await waitFor(() => expect(select).toHaveValue('42'));
  expect(screen.queryByText('My personal account')).toBeNull();
  expect(container.querySelector('[data-team-only]')).toBeVisible();
  expect(container.querySelector('[data-reopen-from-lms]')).toBeNull();
  expect(screen.getByRole('link', { name: /Open your Team, or create your own account/ })).toBeVisible();
  await fireEvent.click(screen.getByRole('checkbox', { name: /tutor/ }));
  const button = container.querySelector('button[type="submit"]');
  if (!(button instanceof HTMLButtonElement)) throw new Error('Missing setup button');
  expect(button).toBeEnabled();
  await fireEvent.click(button);
  await waitFor(() => expect(api).toHaveBeenCalledTimes(2));
  expect(JSON.parse(api.mock.calls[1][1].body)).toMatchObject({ team_id: 42, organization_id: '9', assistant_ids: [5] });
  unmount();
  vi.unstubAllGlobals();
});
