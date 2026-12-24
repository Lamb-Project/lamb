import '@testing-library/jest-dom/vitest';
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/svelte';
import { initI18n, locale, waitLocale } from '$lib/i18n.js';
import Setup from './+page.svelte';
import { submittedOptions } from './submittedOptions.js';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

vi.mock('$app/stores', async () => {
  const { writable } = await import('svelte/store');
  return { page: writable({ url: new URL('http://localhost/m/chat/setup?token=synthetic-launch') }) };
});

it('renders the activity picker before translations load, then translates its name', async () => {
  await locale.set(null);
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({
    modules: [{ name: 'file_evaluation', display_name: 'Supervised Assessment', requires_assistants: true }],
    org_modules: { 9: ['file_evaluation'] },
    org_names: { 9: 'Synthetic university' },
    orgs_with_assistants: { 9: [{ id: 1, name: 'Synthetic evaluator', rubric_eval_ready: true }] },
    modules_fields: {}, creator_access: []
  }) }));
  render(Setup);
  expect(await screen.findByText('Supervised Assessment', { exact: true })).toBeInTheDocument();
  expect(screen.getByRole('radio')).toHaveAttribute('value', 'file_evaluation');
  initI18n();
  await locale.set('es');
  await waitLocale();
  expect(await screen.findByText('Evaluación supervisada', { exact: true })).toBeInTheDocument();
  expect(screen.getByRole('radio')).toHaveAttribute('value', 'file_evaluation');
  expect(screen.getByText('Configuración de la actividad LAMB')).toBeInTheDocument();
  expect(screen.getByText('Seleccionar asistentes')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Guardar y abrir' })).toBeInTheDocument();
});

const both = {
  modules: [
    { name: 'file_evaluation', display_name: 'Assessment', requires_assistants: true },
    { name: 'llm_access', display_name: 'Token pool', requires_assistants: false }
  ],
  org_modules: { 3: ['file_evaluation', 'llm_access'], 4: ['file_evaluation', 'llm_access'] },
  org_names: { 3: 'School A', 4: 'School B' },
  orgs_with_assistants: {
    3: [{ id: 27, name: 'School A evaluator', rubric_eval_ready: true }],
    4: [{ id: 43, name: 'School B evaluator', rubric_eval_ready: true }]
  },
  creator_access: [],
  modules_fields: {
    file_evaluation: [
      { name: 'title', type: 'text', label: 'Assessment title', required: true },
      { name: 'description', type: 'textarea', label: 'Instructions' },
      { name: 'submission_type', type: 'radio', label: 'Participants', required: true, options: [
        { value: 'individual', label: 'Individual' }, { value: 'group', label: 'Group' }
      ] },
      { name: 'max_group_size', type: 'number', label: 'Group size' }
    ],
    llm_access: [
      { name: 'title', type: 'text', label: 'Pool title' },
      { name: 'pool_tokens', type: 'number', label: 'Tokens' }
    ]
  }
};

/** @param {object} [info] */
async function setup(info = both) {
  initI18n();
  await locale.set('en');
  await waitLocale();
  const api = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => info })
    .mockResolvedValue({ ok: false, json: async () => ({ detail: 'Keep editing' }) });
  vi.stubGlobal('fetch', api);
  render(Setup);
  return api;
}

const save = () => screen.getByRole('button', { name: /Save & Launch/ });

it('keeps unsaved forms by organization and activity, including fields with the same name', async () => {
  const api = await setup();
  await fireEvent.click(await screen.findByText('School A'));
  await fireEvent.click(screen.getByText('School A evaluator'));
  await fireEvent.input(screen.getByLabelText(/Activity title/), { target: { value: 'Essay' } });
  await fireEvent.input(screen.getByLabelText(/Activity Description/), { target: { value: 'Course A only' } });
  await fireEvent.click(screen.getByText('Group'));
  await fireEvent.input(screen.getByLabelText(/Max students per group/), { target: { value: '7' } });
  expect(save()).toBeEnabled();

  await fireEvent.click(screen.getByText('LLM access'));
  expect(screen.getByLabelText(/Activity name shown to students/)).toHaveValue('');
  await fireEvent.input(screen.getByLabelText(/Activity name shown to students/), { target: { value: 'Lab' } });
  await fireEvent.input(screen.getByLabelText(/Whole activity/), { target: { value: '300' } });

  await fireEvent.click(screen.getByText('School B'));
  expect(screen.getByLabelText(/Activity name shown to students/)).toHaveValue('');
  expect(screen.getByLabelText(/Whole activity/)).toHaveValue(null);
  await fireEvent.click(screen.getByRole('radio', { name: /Supervised Assessment/ }));
  expect(screen.getByLabelText(/Activity title/)).toHaveValue('');
  expect(screen.getByRole('checkbox', { name: /School B evaluator/ })).not.toBeChecked();
  expect(screen.getByRole('radio', { name: 'Individual' })).toBeChecked();
  expect(save()).toBeDisabled();

  await fireEvent.click(screen.getByText('School A'));
  expect(screen.getByLabelText(/Activity title/)).toHaveValue('Essay');
  expect(screen.getByLabelText(/Activity Description/)).toHaveValue('Course A only');
  expect(screen.getByLabelText(/Max students per group/)).toHaveValue(7);
  expect(screen.getByRole('checkbox', { name: /School A evaluator/ })).toBeChecked();
  await fireEvent.click(screen.getByText('Individual'));
  await fireEvent.click(save());
  await screen.findByText(/Keep editing/);
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({
    token: 'synthetic-launch', organization_id: '3', assistant_ids: [27],
    activity_type: 'file_evaluation', title: 'Essay', description: 'Course A only', submission_type: 'individual'
  });
  await fireEvent.click(screen.getByText('LLM access'));
  expect(screen.queryByText(/Keep editing/)).toBeNull();
  expect(screen.getByLabelText(/Activity name shown to students/)).toHaveValue('Lab');
  expect(screen.getByLabelText(/Whole activity/)).toHaveValue(300);
  await fireEvent.click(save());
  await screen.findByText(/Keep editing/);
  expect(JSON.parse(api.mock.calls[2][1].body)).toEqual({
    token: 'synthetic-launch', organization_id: '3', assistant_ids: [],
    activity_type: 'llm_access', title: 'Lab', pool_tokens: 300
  });
});

it('reconfigures only declared fields, retaining the selected evaluator and fixed visibility', async () => {
  const api = await setup({
    ...both, org_modules: { 3: ['file_evaluation'] }, orgs_with_assistants: { 3: both.orgs_with_assistants[3] },
    existing_activity: {
      organization_id: 3, activity_type: 'file_evaluation', assistant_ids: [27],
      setup_config: { title: 'Revised', evaluator_id: '27', pool_tokens: 667, token: 'stale', organization_id: 4 },
      identify_chat_originator: true, chat_visibility_enabled: false
    }
  });
  expect(await screen.findByLabelText(/Activity title/)).toHaveValue('Revised');
  expect(save()).toBeEnabled();
  await fireEvent.click(save());
  await screen.findByText(/Keep editing/);
  expect(JSON.parse(api.mock.calls[1][1].body)).toEqual({
    token: 'synthetic-launch', organization_id: '3', assistant_ids: [27], activity_type: 'file_evaluation',
    title: 'Revised', submission_type: 'individual', evaluator_id: '27', chat_visibility_enabled: false
  });
});

it('lets a covering instructor replace assistants they cannot select, and tells them', async () => {
  const api = await setup({
    ...both, modules: [{ name: 'chat', display_name: 'Chat', requires_assistants: true }], org_modules: { 3: ['chat'] },
    orgs_with_assistants: { 3: [{ id: 5, name: 'Joan tutor' }] }, modules_fields: { chat: [] },
    existing_activity: { organization_id: 3, activity_type: 'chat', assistant_ids: [4], setup_config: {}, chat_visibility_enabled: true }
  });
  expect(await screen.findByText(/uses assistants that you cannot select/)).toBeInTheDocument();
  expect(save()).toBeDisabled();
  await fireEvent.click(screen.getByRole('checkbox', { name: /Joan tutor/ }));
  await fireEvent.click(save());
  await screen.findByText(/Keep editing/);
  expect(JSON.parse(api.mock.calls[1][1].body).assistant_ids).toEqual([5]);
});

it('drops an evaluator that was removed and keeps an explicit false checkbox', () => {
  const result = submittedOptions('file_evaluation', [{ name: 'include' }], {
    evaluator_id: 27, include: false
  }, [43], { activity_type: 'file_evaluation' });
  expect(result).toEqual({ include: false });
});

it('explains the default visibility of chat text separately from the account name', async () => {
  await setup({
    modules: [{ name: 'chat', display_name: 'Activity chat' }],
    org_modules: { 3: ['chat'] },
    org_names: { 3: 'School A' },
    orgs_with_assistants: { 3: [{ id: 8, name: 'Study aid' }] },
    modules_fields: { chat: [{ name: 'identify_chat_originator', type: 'checkbox', label: 'Identify' }] }
  });
  const control = await screen.findByRole('checkbox', { name: /Show student names on the activity dashboard/ });
  expect(control).not.toBeChecked();
  expect(screen.getByText(/Teachers of this activity can read the conversations.*Creator and LEGATUS hide account identities/)).toBeInTheDocument();
  await locale.set('ca');
  await waitLocale();
  expect(await screen.findByText(/Creator i LEGATUS amaguen la identitat dels comptes/)).toBeInTheDocument();
  expect(control).not.toBeChecked();
});

it('reopens a grading deadline without opting a legacy assignment into model input', async () => {
  const instant = new Date('2029-01-21T00:15:00');
  const api = await setup({
    ...both, org_modules: { 3: ['file_evaluation'] }, orgs_with_assistants: { 3: both.orgs_with_assistants[3] },
    modules_fields: { file_evaluation: [
      ...both.modules_fields.file_evaluation,
      { name: 'deadline', type: 'datetime', required: true, label: 'Due' },
      { name: 'assignment_to_evaluator', type: 'radio', required: true, options: [
        { value: 'system_prompt', label: 'In instructions' }, { value: 'none', label: 'Omit' }
      ] }
    ] },
    existing_activity: {
      organization_id: 3, activity_type: 'file_evaluation', assistant_ids: [27],
      setup_config: { title: 'Essay', deadline: instant.getTime() / 1000 }
    }
  });
  const title = await screen.findByLabelText(/Activity title/);
  expect(screen.getByLabelText(/Deadline/)).toHaveValue('2029-01-21T00:15');
  expect(screen.getByRole('radio', { name: /Do not send it/ })).toBeChecked();
  await fireEvent.input(title, { target: { value: 'Revised' } });
  await fireEvent.click(save());
  await screen.findByText(/Keep editing/);
  expect(JSON.parse(api.mock.calls[1][1].body)).toMatchObject({
    title: 'Revised', assignment_to_evaluator: 'none', deadline: instant.toISOString()
  });
});
