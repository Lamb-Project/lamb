// The same Svelte syntax tree feeds the lint rule and the PR check (#352).
// Inspect script code only. Text, examples, markup and comments are inert.
import { parse } from 'svelte/compiler';

const functions = new Set(['FunctionDeclaration', 'FunctionExpression', 'ArrowFunctionExpression']);
const hooks = new Set(['onMount', '$effect', '$effect.pre']);

function visit(node, handle, parent = null) {
	if (!node?.type || handle(node, parent) === false) return;
	for (const [key, value] of Object.entries(node)) {
		if (['loc', 'leadingComments', 'trailingComments', 'metadata'].includes(key)) continue;
		if (Array.isArray(value)) {
			for (const child of value) if (child?.type) visit(child, handle, node);
		} else if (value?.type) visit(value, handle, node);
	}
}

function path(node) {
	if (node?.type === 'Identifier') return node.name;
	if (node?.type === 'MemberExpression' && !node.computed) {
		const object = path(node.object);
		if (object) return object + '.' + node.property.name;
	}
	return '';
}

function inside(node, block) {
	return block && node.start >= block.start && node.end <= block.end;
}

// A nested callback has its own return paths and cannot finish the caller's work.
function bodyOf(fn) {
	const body = [];
	visit(fn.body, node => {
		if (functions.has(node.type)) return false;
		body.push(node);
	});
	return body;
}

function flagTarget(node, value) {
	if (node.type === 'AssignmentExpression' && node.operator === '=' &&
		node.right.type === 'Literal' && node.right.value === value) return path(node.left);
	if (node.type === 'CallExpression' && node.arguments[0]?.type === 'Literal' &&
		node.arguments[0].value === value && path(node.callee).endsWith('.set')) return path(node.callee.object);
	return '';
}

function alternatives(body, first, second) {
	return body.some(n => (n.type === 'IfStatement' || n.type === 'ConditionalExpression') &&
		inside(first, n.consequent) && inside(second, n.alternate));
}

function loadingFlags(body, report) {
	const finalizers = body.filter(node => node.type === 'TryStatement' && node.finalizer);
	for (const start of body.filter(n => flagTarget(n, true))) {
		const flag = flagTarget(start, true);
		if (!/(^|\.)loading|Loading/.test(flag)) continue;
		const next = body.find(n => n.type === 'AwaitExpression' && n.start > start.start && !alternatives(body, start, n));
		if (!next) continue;
		const reset = finalizers.some(block => (
			(inside(next, block.block) || inside(next, block.handler)) &&
			block.finalizer.start > start.start &&
			body.some(n => inside(n, block.finalizer) && flagTarget(n, false) === flag)
		));
		if (!reset) report(start, 'loading', flag);
	}
}

function lifetime(body, report) {
	const waits = body.filter(node => node.type === 'AwaitExpression');
	if (!waits.length) return;
	const locals = new Set(body.filter(n => n.type === 'VariableDeclarator').map(n => path(n.id)));
	const guards = body.filter(n => n.type === 'IfStatement');
	for (const write of body) {
		let name = '';
		if (write.type === 'AssignmentExpression' || write.type === 'UpdateExpression') name = path(write.left || write.argument);
		if (write.type === 'CallExpression' && /\.(set|update)$/.test(path(write.callee))) name = path(write.callee.object);
		if (!name || locals.has(name.split('.')[0])) continue;
		const wait = waits.filter(n => (n.start < write.start || inside(n, write)) &&
			!alternatives(body, n, write)).at(-1);
		if (!wait) continue;
		const protectedWrite = guards.some(g => {
			if (g.start <= wait.start) return false;
			if (inside(write, g.consequent)) return guardsActive(g.test, true);
			if (!guardsActive(g.test, false)) return false;
			if (inside(write, g.alternate)) return true;
			// A return within an unrelated branch cannot guard the outer scope.
			return g.end <= write.start && exits(g.consequent) &&
				body.some(block => block.type === 'BlockStatement' && block.body.includes(g) && inside(write, block));
		});
		if (!protectedWrite) report(write, 'lifetime', name);
	}
}

// A positive check must hold on every path through its condition. A negated
// guard with an early return has the same effect on the following statements.
function guardsActive(test, truth) {
	if (test.type === 'UnaryExpression' && test.operator === '!') return guardsActive(test.argument, !truth);
	if (test.type === 'LogicalExpression' && ['&&', '||'].includes(test.operator)) {
		const left = guardsActive(test.left, truth);
		const right = guardsActive(test.right, truth);
		return (test.operator === '&&') === truth ? left || right : left && right;
	}
	const name = path(test.type === 'CallExpression' ? test.callee : test).split('.').pop();
	return truth ? /^(?:is)?(?:mounted|active|alive|current)$/i.test(name)
		: /^(?:is)?(?:cancelled|canceled|disposed|destroyed|aborted|stale)$/i.test(name);
}

function exits(node) {
	if (node.type === 'BlockStatement') return node.body.some(exits);
	return node.type === 'ReturnStatement' || node.type === 'ThrowStatement';
}

export function concerns(source) {
	const script = parse(source, {modern:true}).instance?.content;
	const issues = [];
	const callbacks = new WeakSet();
	function report(node, id, flag) {
		issues.push({id, flag, start:node.start, end:node.end, line:node.loc.start.line});
	}
	visit(script, (node, parent) => {
		if (!functions.has(node.type)) return;
		const hook = callbacks.has(node) || (parent?.type === 'CallExpression' && hooks.has(path(parent.callee)));
		if (!hook && !node.async) return;
		const body = bodyOf(node);
		if (hook) {
			for (const call of body) {
				if (call.type === 'CallExpression' && functions.has(call.callee.type)) callbacks.add(call.callee);
			}
		}
		if (!node.async) return;
		loadingFlags(body, report);
		if (hook) lifetime(body, report);
	});
	return issues;
}

export const messages = {
	loading: 'Reset {{flag}} in finally around the asynchronous operation.',
	lifetime: 'Check the component is still active after await before changing {{flag}}.'
};

export const resilience = {
	meta: { type:'problem', schema:[], messages },
	create(context) {
		return {
			Program() {
				const source = context.sourceCode;
				for (const issue of concerns(source.text)) {
					context.report({
						loc: {start:source.getLocFromIndex(issue.start), end:source.getLocFromIndex(issue.end)},
						messageId:issue.id, data:{flag:issue.flag}
					});
				}
			}
		};
	}
};
