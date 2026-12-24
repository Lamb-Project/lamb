import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { parse } from 'svelte/compiler';
import { get } from 'svelte/store';
import { _, addMessages, init, locale } from 'svelte-i18n';
import ts from 'typescript';
import { beforeAll, describe, expect, it } from 'vitest';

const languages = ['en', 'es', 'ca', 'eu'];
const catalogs = languages.map(language => {
	const file = join('src', 'lib', 'locales', language + '.json');
	const raw = readFileSync(file, 'utf8');
	return { language, file, raw, data: JSON.parse(raw) };
});

function keys(value: unknown, prefix = ''): string[] {
	if (typeof value === 'string') {
		if (!value.trim()) throw new Error('Empty translation at ' + prefix);
		return [prefix];
	}
	if (!value || typeof value !== 'object') throw new Error('Invalid entry at ' + prefix);
	return Object.entries(value).flatMap(([name, child]) =>
		keys(child, prefix ? prefix + '.' + name : name)
	);
}

// Inspect the syntax tree as JSON.parse silently discards earlier declarations.
function duplicates(file: string, text: string) {
	const source = ts.parseJsonText(file, text);
	const found: string[] = [];
	function inspect(node: ts.Node) {
		if (ts.isObjectLiteralExpression(node)) {
			const seen = new Set<string>();
			for (const item of node.properties) {
				if (!ts.isPropertyAssignment(item) || !ts.isStringLiteral(item.name)) continue;
				if (seen.has(item.name.text)) {
					const line = source.getLineAndCharacterOfPosition(item.getStart(source)).line + 1;
					found.push(file + ':' + line + ' ' + item.name.text);
				}
				seen.add(item.name.text);
			}
		}
		ts.forEachChild(node, inspect);
	}
	inspect(source);
	return found;
}

function staticLookups(folder: string, ids = new Set<string>()): Set<string> {
	function visit(value: unknown) {
		if (!value || typeof value !== 'object') return;
		const node = value as {type?: string; callee?: {name?: string}; arguments?: {value?: unknown}[]};
		if (node.type === 'CallExpression' && node.callee?.name === '$_') {
			const key = node.arguments?.[0]?.value;
			if (typeof key === 'string') ids.add(key);
		}
		for (const [name, child] of Object.entries(value)) {
			if (name !== 'loc' && name !== 'metadata') visit(child);
		}
	}
	for (const entry of readdirSync(folder, { withFileTypes: true })) {
		const path = join(folder, entry.name);
		if (entry.isDirectory()) staticLookups(path, ids);
		else if (entry.name.endsWith('.svelte')) {
			visit(parse(readFileSync(path, 'utf8'), { modern: true, filename: path }));
		}
	}
	return ids;
}

describe('Creator messages', () => {
	const english = new Set(keys(catalogs[0].data));

	beforeAll(async () => {
		for (const { language, data } of catalogs) addMessages(language, data);
		await init({ initialLocale: 'en', fallbackLocale: 'en' });
	});

	it('detects an earlier nested duplicate even when the last value is valid', () => {
		expect(duplicates('nested.json', '{"a":{"x":"b","x":"c"}}')).toHaveLength(1);
	});

	it('supplies every literal message identifier used by Svelte components', () => {
		const used = staticLookups('src');
		expect(used.size).toBeGreaterThan(500);
		expect([...used].filter(key => !english.has(key))).toEqual([]);
	});

	for (const { language, file, raw, data } of catalogs) {
		it(language + ' has unique keys and the same nonempty messages as English', () => {
			expect(duplicates(file, raw)).toEqual([]);
			expect(new Set(keys(data))).toEqual(english);
		});

		it(language + ' formats data and quantity rather than showing identifiers or braces', async () => {
			await locale.set(language);
			const format = get(_);
			for (const [key, field] of [
				['assistants.create.successMessage', 'name'],
				['assistants.deleteModal.confirmation', 'name'],
				['assistants.form.knowledgeBases.shared', 'shared_by'],
				['agent.history.confirmDeleteSession', 'name'],
				['knowledgeBases.detail.confirmDeleteFile', 'filename'],
				['knowledgeBases.list.shareSuccess', 'name'],
				['knowledgeBases.list.unshareSuccess', 'name'],
				['knowledgeBases.deleteModal.confirmation', 'name'],
				['assistant_not_found', 'id']
			]) {
				const message = format(key, { values: { [field]: 'Núria-007' } });
				expect(message, key).toContain('Núria-007');
				expect(message, key).not.toContain('{');
			}
			for (const key of ['admin.users.modal.bulkDisableConfirm', 'admin.users.modal.bulkEnableConfirm', 'admin.users.bulkActions.selected', 'admin.users.resultsCount.total']) {
				const one = format(key, { values: { count: 1 } });
				const many = format(key, { values: { count: 17 } });
				expect(many).toContain('17');
				expect(many).not.toContain('{');
				expect(one).not.toEqual(many);
			}
			const hint = format('promptTemplates.templateHint', { values: { context: 'CTX', user_input: 'INPUT' } });
			expect(hint).toContain('CTX');
			expect(hint).toContain('INPUT');
		});
	}
});
