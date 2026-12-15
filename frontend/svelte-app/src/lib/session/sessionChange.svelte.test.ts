import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { get } from 'svelte/store';
import { goto } from '$app/navigation';
import { user } from '$lib/stores/userStore';
import { apiAxios, apiFetch } from '$lib/services/apiClient';
import { ensureProfileLoaded, replaceSessionWithToken } from './sessionManager';
import { returnFromTakeover, takeoverReturn } from './takeover';

vi.mock('$app/environment', () => ({browser:true}));
vi.mock('$app/navigation', () => ({goto:vi.fn()}));
vi.mock('$lib/config', () => ({getApiUrl: (path:string) => '/creator'+path}));
vi.mock('$lib/stores/assistantStore', () => ({assistants:{reset:vi.fn()}}));
vi.mock('$lib/stores/assistantConfigStore', () => ({assistantConfigStore:{clearCache:vi.fn()}}));
vi.mock('$lib/stores/rubricStore.svelte.js', () => ({rubricStore:{reset:vi.fn()}}));
vi.mock('$lib/stores/templateStore', () => ({resetTemplateStore:vi.fn()}));
vi.mock('$lib/stores/assistantPublish', () => ({resetAssistantPublishState:vi.fn()}));
vi.mock('$lib/stores/aacStore.svelte', () => ({resetTabs:vi.fn()}));
vi.mock('./takeover', () => ({
	takeoverReturn:vi.fn(), returningFromTakeover:()=>false, returnFromTakeover:vi.fn()
}));

const second = {token:'new', name:'Next teacher', email:'next@example.invalid'};
const profile = {success:true, data:{name:'First teacher',email:'first@example.invalid'}};

function gate() {
	let open!: () => void;
	const wait = new Promise<void>(resolve => {open=resolve;});
	return {wait, open};
}

function delayed(response:Response) {
	const sent = gate(), release = gate();
	vi.stubGlobal('fetch', vi.fn(async () => {
		sent.open();
		await release.wait;
		return response;
	}));
	return {sent:sent.wait, release:release.open};
}

beforeEach(()=>{
	localStorage.clear();
	vi.resetAllMocks();
	user.setToken('old');
});
afterEach(()=>{
	vi.unstubAllGlobals();
	localStorage.clear();
});

it('does not repopulate a logged out user from a delayed profile',async()=>{
	const {sent, release}=delayed(Response.json(profile));
	const request=user.fetchAndPopulateProfile();
	await sent;
	user.logout();
	release();
	await expect(request).resolves.toMatchObject({superseded:true});
	expect(get(user).isLoggedIn).toBe(false);
	expect(localStorage.getItem('userData')).toBeNull();
});

it('discards an old profile after the original token is restored',async()=>{
	const {sent, release}=delayed(Response.json(profile));
	const request=user.fetchAndPopulateProfile();
	await sent;
	user.login(second);
	user.login({...second, token:'old',name:'Restored'});
	release();
	await request;
	expect(get(user).name).toBe('Restored');
	expect(localStorage.getItem('userName')).toBe('Restored');
});

it.each([200,401,503])('a late %i profile cannot change a different session',async status=>{
	const {sent, release}=delayed(Response.json(profile,{status}));
	const request=replaceSessionWithToken('first');
	await sent;
	user.login(second);
	release();
	await expect(request).resolves.toBeNull();
	expect(get(user)).toMatchObject(second);
	expect(localStorage.getItem('userToken')).toBe('new');
	expect(JSON.parse(localStorage.getItem('userData') || '{}')).toEqual(second);
	expect(goto).not.toHaveBeenCalled();
});

it('does not clear another tab’s replacement token on a failed profile',async()=>{
	const {sent, release}=delayed(Response.json({success:false}));
	const request=ensureProfileLoaded();
	await sent;
	localStorage.setItem('userToken','other');
	release();
	await request;
	expect(localStorage.getItem('userToken')).toBe('other');
});

it.each([{}, {name:'  ',email:'x'}, {name:'Teacher',email:42}])('incomplete profile fails bootstrap %j',async data=>{
	vi.stubGlobal('fetch',async()=>Response.json({success:true,data}));
	await expect(replaceSessionWithToken('current')).rejects.toThrow('missing required fields');
	expect(get(user).isLoggedIn).toBe(false);
});

it('keeps the active account when a different explicit credential is rejected',async()=>{
	vi.stubGlobal('fetch',async()=>new Response(null,{status:401}));
	const res=await apiFetch('/example',{headers:{authorization:'Bearer unrelated'}});
	expect(res.status).toBe(401);
	expect(get(user).token).toBe('old');
	expect(goto).not.toHaveBeenCalled();
});

it('returns from a support session when its current request expires',async()=>{
	vi.mocked(takeoverReturn).mockReturnValue({token:'admin', userData:{}});
	vi.stubGlobal('fetch',async()=>new Response(null,{status:401}));
	await expect(apiFetch('/example')).rejects.toThrow('Session expired');
	expect(returnFromTakeover).toHaveBeenCalledWith(false);
	expect(goto).not.toHaveBeenCalled();
});

it.each(['fetch','axios'])('expires the active session exactly once through %s',async transport=>{
	vi.stubGlobal('fetch',async()=>new Response(null,{status:401}));
	const expired=()=>transport==='fetch' ? apiFetch('/example') : apiAxios.get('/example',{
		adapter: async config=>{ throw {response:{status:401},config}; }
	});
	const results=await Promise.allSettled([expired(), expired()]);
	expect(results.every(item=>item.status==='rejected')).toBe(true);
	expect(goto).toHaveBeenCalledTimes(1);
	expect(get(user).isLoggedIn).toBe(false);
});

it('checks the actual Axios request when its rejection arrives late',async()=>{
	const sent=gate(), release=gate();
	const request=apiAxios.get('/example',{
		adapter:async config=>{
			sent.open();
			await release.wait;
			throw {response:{status:401},config};
		}
	});
	await sent.wait;
	user.login(second);
	release.open();
	await expect(request).rejects.toMatchObject({response:{status:401}});
	expect(get(user)).toMatchObject(second);
	expect(goto).not.toHaveBeenCalled();
});
