import {describe,it,expect,vi} from 'vitest';
vi.mock('$lib/i18n',async()=>{const {writable}=await import('svelte/store');return {locale:writable('es')};});
vi.mock('$lib/services/frontendManage',()=>({serveFrontendAction:vi.fn()}));
vi.mock('$lib/services/apiClient',()=>({apiJson:vi.fn(),apiFetch:vi.fn()}));
import {serveFrontendAction} from '$lib/services/frontendManage';
import {locale} from '$lib/i18n';
import {apiFetch,apiJson} from '$lib/services/apiClient';
import {getSession,createSession,sendMessage,sendMessageStream,previewContinuation,confirmContinuation} from './aacService';
describe('opening a saved conversation', () => {
    it('distinguishes a new session from a damaged or mismatched transcript', async () => {
        for (const reply of [null, {}, {id:'selected'}, {id:'other',conversation:[]},
            {id:'selected',conversation:'missing'}, {id:'selected',conversation:[null]},
            {id:'selected',conversation:[{role:'user', content:42}]}]) {
            vi.mocked(apiJson).mockResolvedValueOnce(reply);
            await expect(getSession('selected')).rejects.toThrow('Invalid LEGATUS conversation');
        }
        for (const conversation of [[],[{role:'assistant',content:'Ready'}]]) {
            const saved = {id:'selected',conversation};
            vi.mocked(apiJson).mockResolvedValueOnce(saved);
            await expect(getSession('selected')).resolves.toEqual(saved);
        }
    });
});

describe('AAC language metadata',()=>{
 it('reads the current UI locale for each normal or startup turn and preserves exact user text',async()=>{
  for(const language of ['es','en','ca','eu']){
   locale.set(language);
   await sendMessage('existing','sí');
   expect(JSON.parse(apiJson.mock.lastCall[1].body)).toEqual({message:'sí',ui_language:language});
   apiFetch.mockResolvedValue({ok:true,body:{getReader:()=>({read:async()=>({done:true}),cancel:vi.fn(),releaseLock:vi.fn()})}});
   await sendMessageStream('existing','[System: Skill startup]',vi.fn());
   expect(JSON.parse(apiFetch.mock.lastCall[1].body)).toMatchObject({message:'[System: Skill startup]',ui_language:language});
  }
 });
});

it('dispatches live navigation once without starting a polling side channel',async()=>{
 vi.clearAllMocks();
 const action={action_id:'a',operation:'current'};
 const body=[{frontend_action:action},{frontend_action:action},{content:'done'},{done:true}].map(x=>'data: '+JSON.stringify(x)+'\n\n').join('');
 let sent=false;
 apiFetch.mockResolvedValue({ok:true,body:{getReader:()=>({read:async()=>sent?{done:true}:(sent=true,{done:false,value:new TextEncoder().encode(body)}),cancel:vi.fn(),releaseLock:vi.fn()})}});
 const chunks=vi.fn();
 await sendMessageStream('s','hello',chunks);
 expect(serveFrontendAction).toHaveBeenCalledOnce();
 expect(serveFrontendAction.mock.calls[0][2]).toEqual(action);
 expect(apiJson).not.toHaveBeenCalled();
 expect(chunks).toHaveBeenCalledWith('done');
});

it('captures the UI language when creating both free-form and skill sessions',async()=>{
 for(const params of [{},{skill:'about-lamb'}]) {
  locale.set('es');await createSession(params);
  expect(JSON.parse(apiJson.mock.lastCall[1].body).ui_language).toBe('es');
 }
});


it.each(['new_conversation','shorter_answer'])('keeps %s after an error without a second failure', async recovery => {
    const status = vi.fn(), onError = vi.fn(), done = vi.fn();
    const line = JSON.stringify({error:'size stop', recovery});
    vi.mocked(apiFetch).mockResolvedValueOnce(new Response('data: '+line+'\n\ndata: [DONE]\n\n'));
    await sendMessageStream('s','hello',vi.fn(),done,onError,status);
    expect(status).toHaveBeenCalledWith({status:'size_recovery', recovery});
    expect(onError).toHaveBeenCalledExactlyOnceWith('size stop');
    expect(done).not.toHaveBeenCalled();
});

it('sends only the preview revision to the same owner-scoped route', async () => {
    const signal = new AbortController().signal;
    await previewContinuation('a/b', signal);
    expect(apiJson).toHaveBeenLastCalledWith('/aac/sessions/a%2Fb/continuation',{signal,cache:'no-store'});
    await confirmContinuation('a/b', 'selected', signal);
    expect(apiJson).toHaveBeenLastCalledWith('/aac/sessions/a%2Fb/continuation',
        {method:'POST',signal,body:JSON.stringify({revision:'selected'})});
});
