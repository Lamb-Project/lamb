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
const settings = () => ({provider:'',model:'',language_fallbacks:{},utility_provider:'',utility_model:''});
const about = '## What changed\n\nGuides are advice.\n\n## Guides in this version\n\n| Guide | What it helps with |\n|---|---|\n| `create-assistant` | Guide through creating a new assistant |\n';
const response = (overrides={}) => ({settings:settings(),models:{ollama:['qwen'],openai:['hosted']},inherited_model:{provider:'ollama',model:'qwen'},pack:{version:'fixture',summary:'Current guides',about},tools_reference:'# Installed command reference\n- lamb assistant create',...overrides});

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
        await screen.findByText('fixture');
        expect(axios.get).toHaveBeenCalledTimes(2);
        expect(screen.queryByRole('checkbox',{name:en.aacSettings.contextEnable})).toBeNull();
        await fireEvent.click(save());
        await screen.findByRole('status');
        expect(axios.put.mock.calls[0][1]).not.toHaveProperty('context_budget');
    });
    it('saves explicit driver and fallback for the selected organisation', async () => {
        render(AgentSettings,{org:'my school'});
        const provider = await screen.findByRole('combobox',{name:'LAMB LEGATUS provider'});
        await fireEvent.change(provider,{target:{value:'ollama'}});
        await fireEvent.change(screen.getByRole('combobox',{name:'LAMB LEGATUS model'}),{target:{value:'qwen'}});
        await fireEvent.change(screen.getByRole('combobox',{name:'Euskara fallback'}),{target:{value:'es'}});
        await fireEvent.click(screen.getByRole('button',{name:'Save LAMB LEGATUS settings'}));
        await screen.findByRole('status');
        expect(axios.put).toHaveBeenCalledWith('/creator/admin/org-admin/settings/aac?org=my%20school',expect.objectContaining({provider:'ollama',model:'qwen',language_fallbacks:{eu:'es'}}),{headers:{Authorization:'Bearer fixture-token'}});
        expect(axios.put.mock.calls[0][1]).not.toHaveProperty('pack_version');
    });
    it('shows the current guides and the document without offering a choice', async () => {
        const {container} = render(AgentSettings);
        expect(await screen.findByText('fixture')).toBeInTheDocument();
        expect(container.querySelector('[data-guide-version]')).toHaveTextContent('Current guides');
        expect(container.querySelector('input[name="pack-line"]')).toBeNull();
        expect(screen.queryByRole('checkbox',{name:/Development mode/})).toBeNull();
        expect(screen.queryByRole('combobox',{name:'Pinned version'})).toBeNull();
        expect(container.querySelector('[data-pack-about]')).toBeNull();
        await fireEvent.click(screen.getByRole('button',{name:'What is in this version'}));
        const document = container.querySelector('[data-pack-about]');
        if (!document) throw new Error('Missing current guides');
        expect(document.querySelector('h2')).toHaveTextContent('What changed');
        expect(document.querySelector('table')).toHaveTextContent('create-assistant');
        expect(screen.getByText('Tools in this LAMB version')).toBeInTheDocument();
        expect(container.querySelector('details pre')).toHaveTextContent('lamb assistant create');
    });
    it('renders labels in every frontend locale without changing API values', async () => {
        for (const [code, label] of [['es','Proveedor de LAMB LEGATUS'],['ca','Proveïdor de LAMB LEGATUS'],['eu','LAMB LEGATUSen hornitzailea']]) {
            locale.set(code);render(AgentSettings);
            const provider = await screen.findByRole('combobox',{name:label});
            expect(provider).toHaveValue('');
            expect(provider.querySelector('option[value="ollama"]')).not.toBeNull();
            expect(screen.getByText('fixture')).toBeInTheDocument();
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
