import assert from 'node:assert/strict';
import test from 'node:test';
import { ESLint } from 'eslint';
import { concerns } from './resilience.js';

const sample = code => '<script>\n' + code + '\n</script>';
const problems = code => concerns(sample(code)).map(issue => [issue.id, issue.flag]);

test('loading needs its own reset on success, exceptions and early returns', () => {
	for (const bad of [
		'await load(); loading = false;',
		'try { await load(); } catch { loading = false; }',
		'try { await load(); } finally { other = false; }',
		'try { await load(); } finally { later(() => { loading = false; }); }',
		'await tick(); try { await load(); } finally { loading = false; }'
	]) assert.deepEqual(problems('async function f(){ loading = true; ' + bad + ' }'), [['loading','loading']]);
	assert.deepEqual(problems('async function f(){ loading = true; try { await load(); } finally { loading = false; } }'), []);
	assert.deepEqual(problems('async function f(){ view.isLoading = true; await load(); }'), [['loading','view.isLoading']]);
	assert.deepEqual(problems('async function f(){ loading.set(true); await load(); }'), [['loading','loading']]);
	assert.deepEqual(problems('async function f(){ loading.set(true); try { await load(); } finally { loading.set(false); } }'), []);
});

test('guard the result after the await in lifecycle callbacks', () => {
	for (const hook of ['onMount', '$effect', '$effect.pre']) {
		const mount = body => hook + '(async () => { ' + body + ' });';
		for (const bad of [
			'view = await load();',
			'if (alive) view = await load();',
			'const n = await load(); if (cond) { if (!alive) return; } view = n;',
			'const n = await load(); if (cancelled) view = n;',
			'const n = await load(); if (alive || other) view = n;',
			'await load(); if (!alive) return; await tick(); view.set(1);',
			'await load(); if (alive) return; view++;'
		]) assert.deepEqual(problems(mount(bad)), [['lifetime','view']], bad);
		for (const good of [
			'const n = await load(); if (!alive || stale) return; view = n;',
			'const n = await load(); if (isMounted && other) view = n;',
			'await load(); if (controller.signal.aborted) return; view++;',
			'await load(); if (cancelled) return; view.set(1);',
			'if (cond) { await load(); } else { view++; }',
			'let local; local = await load();'
		]) assert.deepEqual(problems(mount(good)), [], good);
	}
	assert.deepEqual(problems('$effect(() => { (async () => { await load(); view++; })(); });'), [['lifetime','view']]);
});

test('inspect actual Svelte script code including TS, not strings, comments or markup', () => {
	const source = '<script lang="ts">\nlet val: number; // loading = true; await f();\n' +
		'const example = "onMount(async () => { something = await f() });";\n' +
		'onMount(async () => { val = await load(); });\n</script>\n<p>loading = true</p>';
	assert.deepEqual(concerns(source).map(i => [i.flag, i.line]), [['val',4]]);
});

test('the project ESLint configuration reports both problems at their source lines', async () => {
	const [result] = await new ESLint().lintText(sample('let loading, result;\nonMount(async () => {\nloading = true;\nresult = await call();\n});'), {filePath:'src/Example.svelte'});
	assert.deepEqual(result.messages.filter(m => m.ruleId === 'lamb/resilience').map(m => [m.messageId,m.line]),
		[['loading',4], ['lifetime',5]]);
});
