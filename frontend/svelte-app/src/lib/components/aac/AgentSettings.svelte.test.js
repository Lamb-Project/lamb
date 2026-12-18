import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/svelte';
import { addMessages, init, locale } from 'svelte-i18n';
import en from '$lib/locales/en.json';
import es from '$lib/locales/es.json';
import ca from '$lib/locales/ca.json';
import eu from '$lib/locales/eu.json';
const axios = vi.hoisted(() => ({get:vi.fn(), put:vi.fn()}));
vi.mock('axios', () => ({default:axios}));
vi.mock('$lib/config', () => ({getApiUrl: (/** @type {string} */ path) => '/creator'+path}));
import AgentSettings from './AgentSettings.svelte';

for (const [code, messages] of Object.entries({en, es, ca, eu})) addMessages(code, messages);
init({fallbackLocale:'en', initialLocale:'en'});
const settings = () => ({provider:'',model:'',language_fallbacks:{},pack_line:'stable',pack_dev_mode:false,utility_provider:'',utility_model:''});
const about = '## What changed\n\nGuides are advice.\n\n## Guides in this version\n\n| Guide | What it helps with |\n|---|---|\n| `create-assistant` | Guide through creating a new assistant |\n';
const lines = () => [
    {line:'stable',version:'1.13.6',development:false,summary:'The pack that ships with this LAMB.',about},
    {line:'legacy-1',version:null,development:true,summary:'',about:''},
    {line:'legacy-2',version:null,development:true,summary:'',about:''},
    {line:'rc',version:null,development:true,summary:'',about:''},
    {line:'beta',version:'2.0-beta.1',development:true,summary:'Being written: guidance only.',about:'## What changed\n\nNew.\n'},
];
const response = (overrides={}) => ({settings:settings(),models:{ollama:['qwen'],openai:['hosted']},inherited_model:{provider:'ollama',model:'qwen'},pack_lines:lines(),pack_notice:null,tools_reference:'# Installed command reference\n- lamb assistant create',...overrides});

describe('organisation agent settings', () => {
    beforeEach(() => {
        cleanup();vi.clearAllMocks();locale.set('en');localStorage.setItem('userToken','fixture-token');
        axios.get.mockResolvedValue({data:response()});
        axios.put.mockImplementation(async (_, payload) => ({data:{settings:JSON.parse(JSON.stringify(payload))}}));
    });
    const selected = {provider:'ollama',model:'qwen',endpoint_id:'local'};
    const counts = {window:65536, operating_limit:49152, output_reserve:3072, reasoning_reserve:1024};
    const endpoints = {ollama:'local',openai:'cloud'};
    const save = () => screen.getByRole('button',{name:en.aacSettings.saveSettings});

    it.each(Object.entries({en,es,ca,eu}))('sizes the inherited driver and round-trips the measured profile in %s', async (code,messages) => {
        await locale.set(code);
        axios.get.mockResolvedValue({data:response({context_endpoints:endpoints})});
        render(AgentSettings);
        const t = messages.aacSettings;
        const toggle = await screen.findByRole('checkbox',{name:t.contextEnable});
        const submit = screen.getByRole('button',{name:t.saveSettings});
        await fireEvent.click(toggle);
        expect(submit).toBeDisabled();
        const width = screen.getByRole('spinbutton',{name:t.contextWindow});
        const usable = screen.getByRole('spinbutton',{name:t.contextLimit});
        await fireEvent.input(width,{target:{value:'32767'}});
        expect(screen.getByRole('alert')).toHaveTextContent(t.contextMinimum);
        await fireEvent.input(width,{target:{value:'65536'}});
        expect(usable).toHaveValue(65536);
        await fireEvent.input(usable,{target:{value:'65537'}});
        expect(screen.getByRole('alert')).toHaveTextContent(t.contextOperatingError);
        await fireEvent.input(usable,{target:{value:'4096'}});
        expect(screen.getByRole('alert')).toHaveTextContent(t.contextReserveError);
        await fireEvent.input(usable,{target:{value:'49152'}});
        expect(screen.getByText(t.contextRoom.replace('{count}','45056'))).toBeVisible();
        await fireEvent.click(submit);
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1].context_budget).toEqual({...selected,...counts});
        await fireEvent.click(toggle);
        expect(screen.queryByRole('status')).toBeNull();
        await fireEvent.click(submit);
        await screen.findByRole('status');
        expect(axios.put.mock.calls[1][1].context_budget).toBeNull();
    });

    it('does not request a deletion when the editor opened with no limit', async () => {
        axios.get.mockResolvedValue({data:response({context_endpoints:endpoints})});
        render(AgentSettings);
        await screen.findByRole('checkbox',{name:en.aacSettings.contextEnable});
        await fireEvent.click(save());
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1]).not.toHaveProperty('context_budget');
    });

    it('never applies an old profile after the endpoint or provider changes', async () => {
        const saved = {...settings(), context_budget:{...selected,...counts,endpoint_id:'old'}};
        axios.get.mockResolvedValue({data:response({settings:saved,context_endpoints:endpoints})});
        render(AgentSettings);
        const t = en.aacSettings;
        expect(await screen.findByRole('alert')).toHaveTextContent(t.contextChanged);
        expect(save()).toBeDisabled();
        await fireEvent.change(screen.getByRole('combobox',{name:t.provider}),{target:{value:'openai'}});
        expect(screen.queryByRole('button',{name:t.contextRecheck})).toBeNull();
        await fireEvent.change(screen.getByRole('combobox',{name:t.model}),{target:{value:'hosted'}});
        await fireEvent.click(screen.getByRole('button',{name:t.contextRecheck}));
        expect(save()).toBeDisabled();
        const width = screen.getByRole('spinbutton',{name:t.contextWindow});
        expect(width).toHaveValue(null);
        await fireEvent.input(width,{target:{value:'131072'}});
        await fireEvent.input(screen.getByRole('spinbutton',{name:t.contextReasoning}),{target:{value:'0'}});
        await fireEvent.click(save());
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1].context_budget).toEqual({model:'hosted',provider:'openai',endpoint_id:'cloud',
            window:131072, operating_limit:131072, output_reserve:3072, reasoning_reserve:0});
    });

    it('never submits defaults after a failed read and omits the option for older servers', async () => {
        axios.get.mockRejectedValueOnce(new Error('Read failed'));
        render(AgentSettings);
        await fireEvent.click(await screen.findByRole('button',{name:en.aacSettings.retrySettings}));
        await screen.findByRole('radiogroup');
        expect(axios.get).toHaveBeenCalledTimes(2);
        expect(screen.queryByRole('checkbox',{name:en.aacSettings.contextEnable})).toBeNull();
        await fireEvent.click(save());
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1]).not.toHaveProperty('context_budget');
    });
    it.each(['rc', 'beta', 'legacy-1', 'legacy-2'])('keeps an unavailable %s selected and explains the fallback', async (line) => {
        const rows = lines().map(row => row.line === line ? {...row, version:null} : row);
        const choice = {...settings(), pack_line:line, pack_dev_mode:true};
        const resolution = {requested_line:line, effective_line:'stable', effective_version:'1.13.6', fallback_reason:'empty_line'};
        axios.get.mockResolvedValue({data:response({settings:choice,pack_lines:rows,pack_resolution:resolution})});
        const {container} = render(AgentSettings);
        await screen.findByRole('radiogroup');
        const selected = container.querySelector('[data-pack-line="'+line+'"] input');
        expect(selected).toBeChecked();
        expect(selected).toBeDisabled();
        const note = container.querySelector('[data-pack-fallback]');
        expect(note).toHaveTextContent('using stable 1.13.6');
        expect(note).toHaveTextContent('will return');
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1].pack_line).toBe(line);
        expect(axios.put.mock.calls[0][1]).not.toHaveProperty('pack_resolution');
        await fireEvent.click(screen.getAllByRole('radio')[0]);
        expect(container.querySelector('[data-pack-fallback]')).toBeNull();
    });

    it('updates the displayed version if a new candidate appears before a save', async () => {
        const choice = {...settings(), pack_line:'rc', pack_dev_mode:true};
        const waiting = {requested_line:'rc', effective_line:'stable', effective_version:'1.13.6', fallback_reason:'empty_line'};
        const available = {requested_line:'rc', effective_line:'rc', effective_version:'2.0-rc.2', fallback_reason:null};
        axios.get.mockResolvedValue({data:response({settings:choice,pack_resolution:waiting})});
        const {container} = render(AgentSettings);
        await screen.findByRole('radiogroup');
        expect(container.querySelector('[data-pack-fallback]')).toHaveTextContent('Release candidate');
        const rows = lines().map(row => row.line === 'rc' ? {...row,version:'2.0-rc.2'} : row);
        axios.put.mockResolvedValue({data:{settings:choice,pack_lines:rows,pack_resolution:available}});
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await screen.findByRole('status');
        expect(container.querySelector('[data-pack-fallback]')).toBeNull();
        expect(container.querySelector('[data-pack-line="rc"]')).toHaveTextContent('2.0-rc.2');
        expect(container.querySelector('[data-pack-line="rc"] input')).toBeChecked();
        expect(container.querySelector('[data-pack-line="rc"] input')).toBeEnabled();
    });

    it.each(Object.entries({en,es,ca,eu}))('explains empty lines in %s without changing developer mode', async (code, messages) => {
        await locale.set(code);
        const choice = {...settings(), pack_line:'rc', pack_dev_mode:true};
        const waiting = {requested_line:'rc', effective_line:'stable', effective_version:'1.13.6', fallback_reason:'empty_line'};
        axios.get.mockResolvedValue({data:response({settings:choice,pack_resolution:waiting})});
        const {container} = render(AgentSettings);
        await screen.findByRole('radiogroup');
        const wording = messages.aacSettings;
        const expected = wording.lineFallback.replace('{line}', wording.rc).replace('{version}', '1.13.6');
        expect(container.querySelector('[data-pack-fallback]')).toHaveTextContent(expected);
        await fireEvent.click(screen.getByRole('checkbox'));
        expect(container.querySelector('[data-pack-fallback]')).toBeNull();
        expect(container.querySelector('[data-pack-line="rc"]')).toBeNull();
        expect(container.querySelector('[data-pack-line="stable"] input')).toBeChecked();
    });

    it('saves explicit driver and fallback for the selected organisation, following the stable line', async () => {
        render(AgentSettings,{org:'my school'});
        const provider = await screen.findByRole('combobox',{name:'LAMB LEGATUS provider'});
        await fireEvent.change(provider,{target:{value:'ollama'}});
        await fireEvent.change(screen.getByRole('combobox',{name:'LAMB LEGATUS model'}),{target:{value:'qwen'}});
        await fireEvent.change(screen.getByRole('combobox',{name:'Euskara fallback'}),{target:{value:'es'}});
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await screen.findByRole('status');
        expect(axios.put).toHaveBeenCalledWith('/creator/admin/org-admin/settings/aac?org=my%20school',expect.objectContaining({provider:'ollama',model:'qwen',language_fallbacks:{eu:'es'},pack_line:'stable',pack_dev_mode:false}),{headers:{Authorization:'Bearer fixture-token'}});
        expect(axios.put.mock.calls[0][1]).not.toHaveProperty('pack_version');
    });
    it('offers only the stable line, with its version, summary and document, until development mode is on', async () => {
        const {container} = render(AgentSettings);
        const group = await screen.findByRole('radiogroup',{name:'Knowledge pack line'});
        expect([...container.querySelectorAll('[data-pack-line]')].map(e => e.getAttribute('data-pack-line'))).toEqual(['stable']);
        expect(group).toHaveTextContent('Stable');expect(group).toHaveTextContent('1.13.6');
        expect(group).toHaveTextContent('The pack that ships with this LAMB.');
        expect(screen.queryByRole('combobox',{name:'Pinned version'})).toBeNull();
        expect(container.querySelector('[data-pack-about]')).toBeNull();
        await fireEvent.click(screen.getByRole('button',{name:'What is in this version'}));
        const document = container.querySelector('[data-pack-about="stable"]');
        if (!document) throw new Error('Missing stable pack guide');
        expect(document.querySelector('h2')).toHaveTextContent('What changed');
        expect(document.querySelector('table')).toHaveTextContent('create-assistant');
        expect(screen.getByText('Tools in this LAMB version')).toBeInTheDocument();
        expect(container.querySelector('details pre')).toHaveTextContent('lamb assistant create');
    });
    it('shows rc and beta in development mode, saves the beta, and returns to stable when the mode is left', async () => {
        const {container} = render(AgentSettings);
        await screen.findByRole('radiogroup',{name:'Knowledge pack line'});
        await fireEvent.click(screen.getByRole('checkbox',{name:/Development mode/}));
        expect([...container.querySelectorAll('[data-pack-line]')].map(e => e.getAttribute('data-pack-line'))).toEqual(['stable','rc','beta']);
        const [stable, rc, beta] = screen.getAllByRole('radio');
        expect(rc).toBeDisabled();
        expect(container.querySelector('[data-pack-line="rc"]')).toHaveTextContent('none at the moment');
        await fireEvent.click(beta);
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1]).toEqual(expect.objectContaining({pack_line:'beta',pack_dev_mode:true}));
        await fireEvent.click(screen.getByRole('checkbox',{name:/Development mode/}));
        expect(screen.getAllByRole('radio')).toHaveLength(1);
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await waitFor(() => expect(axios.put).toHaveBeenCalledTimes(2));
        expect(axios.put.mock.calls[1][1]).toEqual(expect.objectContaining({pack_line:'stable',pack_dev_mode:false}));
        expect(stable).toBeDefined();
    });
    it('shows installed previous versions only in development mode and says once that an exact version is no longer followed', async () => {
        const rows = lines();rows[1] = {line:'legacy-1',version:'1.13.6',development:true,summary:'The pack of the previous LAMB.',about:''};rows[0].version='2.0';
        axios.get.mockResolvedValue({data:response({pack_lines:rows,pack_notice:{retired_version:'1.0.0',line:'stable'}})});
        const {container} = render(AgentSettings);
        await screen.findByRole('radiogroup',{name:'Knowledge pack line'});
        const shown = () => [...container.querySelectorAll('[data-pack-line]')].map(e => e.getAttribute('data-pack-line'));
        expect(shown()).toEqual(['stable']);
        await fireEvent.click(screen.getByRole('checkbox',{name:/Development mode/}));
        expect(shown()).toEqual(['stable','legacy-1','rc','beta']);
        expect(container.querySelector('[data-pack-line="legacy-1"]')).toHaveTextContent('Previous version');
        expect(container.querySelector('[data-pack-notice]')).toHaveTextContent('had chosen version 1.0.0, which is no longer installed');
        await fireEvent.click(screen.getAllByRole('radio')[1]);
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1]).toMatchObject({pack_line:'legacy-1', pack_dev_mode:true});
        await fireEvent.click(screen.getByRole('checkbox',{name:/Development mode/}));
        expect(shown()).toEqual(['stable']);
        expect(screen.getByRole('radio')).toBeChecked();
        await fireEvent.click(save());
        await waitFor(() => expect(axios.put).toHaveBeenCalledTimes(2));
        expect(axios.put.mock.calls[1][1]).toMatchObject({pack_line:'stable', pack_dev_mode:false});
        expect(container.querySelector('[data-pack-notice]')).toBeNull();
    });
    it('renders labels in every frontend locale without changing API values', async () => {
        for (const [code, label] of [['es','Proveedor de LAMB LEGATUS'],['ca','Proveïdor de LAMB LEGATUS'],['eu','LAMB LEGATUSen hornitzailea']]) {
            locale.set(code);render(AgentSettings);
            const provider = await screen.findByRole('combobox',{name:label});
            expect(provider).toHaveValue('');
            expect(provider.querySelector('option[value="ollama"]')).not.toBeNull();
            expect(screen.getByRole('radiogroup',{name:{es:'Línea del paquete de conocimiento',ca:'Línia del paquet de coneixement',eu:'Ezagutza-paketearen lerroa'}[code]})).toBeInTheDocument();
            cleanup();
        }
    });
    it('allows a named model when the catalogue is unknown and preserves saved utility selection', async () => {
        axios.get.mockResolvedValue({data:response({models:{ollama:[]},settings:{...settings(),provider:'ollama',model:'existing',utility_provider:'ollama',utility_model:'utility'}})});
        render(AgentSettings);
        const model = await screen.findByRole('textbox',{name:'LAMB LEGATUS model'});
        expect(model).toHaveValue('existing');
        expect(screen.getByRole('textbox',{name:'Utility model'})).toHaveValue('utility');
        await fireEvent.input(model,{target:{value:'named-model'}});
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1].model).toBe('named-model');
    });
    it('keeps the unsaved selection and exposes a rejected policy without claiming success', async () => {
        axios.put.mockRejectedValue({response:{data:{detail:'Fallbacks cannot form cycles'}}});
        render(AgentSettings);
        await screen.findByRole('combobox',{name:'LAMB LEGATUS provider'});
        await fireEvent.change(screen.getByRole('combobox',{name:'Euskara fallback'}),{target:{value:'es'}});
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        expect(await screen.findByRole('alert')).toHaveTextContent('Fallbacks cannot form cycles');
        expect(screen.queryByRole('status')).toBeNull();
        expect(screen.getByRole('combobox',{name:'Euskara fallback'})).toHaveValue('es');
    });
});
