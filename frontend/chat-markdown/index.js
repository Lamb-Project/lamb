/**
 * Markdown + LaTeX rendering with HTML sanitization.
 *
 * Combines the unified/remark/rehype pipeline for markdown-to-HTML
 * conversion with KaTeX for LaTeX math rendering, then sanitizes
 * the output with DOMPurify.
 *
 * Use `renderMarkdownWithMath()` anywhere you would previously write
 * `{@html marked(text)}` to also get rendered LaTeX formulas.
 *
 * Three rules hold for every message:
 * - Math is `$...$`, `$$...$$`, `\(...\)` and `\[...\]`. A dollar that looks like a price is a dollar.
 * - Nothing a participant wrote disappears. Raw HTML, HTML comments and unused link or footnote
 *   definitions are shown as written. Only `<br>`, `<sub>`, `<sup>` and video players render.
 * - The function never throws. A message it cannot render comes back as escaped text.
 */

import { unified } from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import remarkRehype, { defaultHandlers } from 'remark-rehype';
import { videoHandlers, mediaPolicy, hiddenPicture } from './video.js';
import rehypeKatex from 'rehype-katex';
import rehypeStringify from 'rehype-stringify';
import DOMPurify from 'dompurify';
import 'katex/dist/katex.min.css';

export { withFigures, documentLinks } from './figures.js';

const digit = (code) => code !== null && code >= 48 && code <= 57;
const lineEnd = (code) => code !== null && code < -2;
const blank = (code) => lineEnd(code) || code === -2 || code === -1 || code === 32;

/**
 * The single-dollar rule of Pandoc, applied to the `$` tokenizer of remark-math: the opening `$` is
 * followed by a non-space character, the closing `$` is preceded by one and is not followed by a
 * digit. A `$` that fails the rule is literal, so "costs $5 and $10" stays text.
 */
function strictDollars(tokenize) {
	return function (effects, ok, nok) {
		const self = this;
		return tokenize.call(self, effects, (code) => {
			const events = self.events;
			const math = events[events.length - 1][1];
			const close = events[events.length - 2][1];
			let index = events.length - 1;
			while (events[index][1] !== math || events[index][0] !== 'enter') index--;
			const open = events[index + 1][1];
			if (open.end.offset - open.start.offset === 1) {
				const body = self.sliceSerialize({ start: open.end, end: close.start });
				if (/^\s|\s$/.test(body) || digit(code)) return nok(code);
			}
			return ok(code);
		}, nok);
	};
}

// Blocks of text in which a search for `\)` or `\]` already reached the end without finding one.
const unclosed = new WeakMap();

/**
 * `\(...\)` and `\[...\]` inside a paragraph, a heading or a table cell. Emits the tokens of
 * remark-math, so the result is the same node as `$...$`. Without a closing delimiter in the same
 * block, or with nothing between the two, the backslash stays an ordinary Markdown escape.
 */
function backslashMath(effects, ok, nok) {
	const self = this;
	let close;
	let filled = false;
	let token;
	return start;

	function start(code) {
		effects.enter('mathText');
		effects.enter('mathTextSequence');
		effects.consume(code);
		return open;
	}

	function open(code) {
		if (code !== 40 && code !== 91) return nok(code);
		close = code === 40 ? 41 : 93;
		// One failed search per block is enough: a later opener cannot find a closer either.
		if (unclosed.get(self)?.has(close)) return nok(code);
		effects.consume(code);
		effects.exit('mathTextSequence');
		return between;
	}

	function between(code) {
		if (code === null) {
			if (!unclosed.has(self)) unclosed.set(self, new Set());
			unclosed.get(self).add(close);
			return nok(code);
		}
		if (lineEnd(code)) {
			effects.enter('lineEnding');
			effects.consume(code);
			effects.exit('lineEnding');
			return between;
		}
		if (code === 92) {
			token = effects.enter('mathTextSequence');
			effects.consume(code);
			return afterBackslash;
		}
		effects.enter('mathTextData');
		return data(code);
	}

	function data(code) {
		if (code === null || code === 92 || lineEnd(code)) {
			effects.exit('mathTextData');
			return between(code);
		}
		if (!blank(code)) filled = true;
		effects.consume(code);
		return data;
	}

	function afterBackslash(code) {
		if (code === close) {
			if (!filled) return nok(code);
			effects.consume(code);
			effects.exit('mathTextSequence');
			effects.exit('mathText');
			return ok;
		}
		// A TeX command, or `\\`: the backslash and the character after it are part of the formula.
		token.type = 'mathTextData';
		filled = true;
		return lineEnd(code) || code === null ? data(code) : (effects.consume(code), data);
	}
}

/** Raw HTML never starts a block, so one tag cannot swallow the lines that follow it. */
function noHtmlBlocks() {
	const data = this.data();
	(data.micromarkExtensions ||= []).push({ disable: { null: ['htmlFlow'] } });
}

/** Registers the two math rules above. Must come after remark-math. */
function chatMath() {
	const extensions = this.data().micromarkExtensions;
	for (const extension of extensions) {
		const dollars = extension.text?.[36];
		if (dollars?.name === 'mathText') {
			extension.text[36] = { ...dollars, tokenize: strictDollars(dollars.tokenize) };
		}
	}
	extensions.push({ text: { 92: { name: 'backslashMath', tokenize: backslashMath } } });
}

const blockOpen = /^(?:[ \t>]|(?:[-*+]|\d{1,9}[.)])(?=[ \t]))*\\\[[ \t]*\r?$/;
const blockClose = /^[ \t>]*\\\][ \t]*\r?$/;

/** True when the line holds `\[` or `\]`. In `\\[4pt]` the bracket is not a delimiter. */
function hasDelimiter(line) {
	for (let at = line.indexOf('\\'); at >= 0; at = line.indexOf('\\', at + 2)) {
		if (line[at + 1] === '[' || line[at + 1] === ']') return true;
	}
	return false;
}

/**
 * Models write block formulas with `\[` and `\]` alone on their lines. Those two lines become `$$`
 * fences, so the block parser of remark-math takes the formula as it is. A formula that opens or
 * closes in the middle of a line is left to the inline rule. Lines inside code blocks are left
 * alone: the first parse only finds out where the code is.
 */
function displayBlocks(text) {
	if (!/\\\[[ \t]*\r?$/m.test(text)) return text;
	const lines = text.split('\n');
	const code = new Set();
	walk(unified().use(remarkParse).use(noHtmlBlocks).parse(text), (node) => {
		if (node.type !== 'code') return;
		for (let line = node.position.start.line; line <= node.position.end.line; line++) code.add(line - 1);
	});
	for (let first = 0; first < lines.length; first++) {
		if (code.has(first) || !blockOpen.test(lines[first])) continue;
		// The formula ends at the next line that holds a delimiter. That line must be a lone `\]`.
		let last = first + 1;
		while (last < lines.length && (code.has(last) || !hasDelimiter(lines[last]))) last++;
		if (last === lines.length || !blockClose.test(lines[last])) continue;
		lines[first] = lines[first].replace('\\[', () => '$$');
		lines[last] = lines[last].replace('\\]', () => '$$');
		first = last;
	}
	return lines.join('\n');
}

function walk(node, visit) {
	visit(node);
	for (const child of node.children || []) walk(child, visit);
}

const literal = (node, source) => ({
	type: 'paragraph',
	children: [{ type: 'text', value: source.slice(node.position.start.offset, node.position.end.offset) }]
});

/** `<br>` becomes a line break, a `<sub>` or `<sup>` pair becomes that element. */
function inlineTags(children) {
	const unpaired = new Set();
	for (let index = 0; index < children.length; index++) {
		const node = children[index];
		if (node.type !== 'html') continue;
		if (/^<br\s*\/?>$/i.test(node.value)) {
			children[index] = { type: 'break', position: node.position };
			continue;
		}
		const tag = /^<(sub|sup)>$/i.exec(node.value)?.[1].toLowerCase();
		if (!tag || unpaired.has(tag)) continue;
		const end = children.findIndex((other, at) =>
			at > index && other.type === 'html' && other.value.toLowerCase() === `</${tag}>`);
		if (end < 0) {
			unpaired.add(tag);
			continue;
		}
		const inner = children.slice(index + 1, end);
		children.splice(index, end - index + 1, { type: 'inlineTag', data: { hName: tag }, children: inner });
	}
}

/**
 * Tree pass between parsing and HTML:
 * - a `\[...\]` formula written inside a line is displayed as a block formula,
 * - the three harmless tags render,
 * - a link or footnote definition that nothing refers to produces no output in Markdown, which
 *   makes it a comment. It is shown as written instead.
 */
function chatTree() {
	return (tree, file) => {
		const source = String(file);
		walk(tree, (node) => {
			if (node.type === 'inlineMath' && source.startsWith('\\[', node.position.start.offset)) {
				node.data.hProperties.className = ['language-math', 'math-display'];
			}
			if (node.children) inlineTags(node.children);
		});
		// Showing a footnote as text removes the references inside it, so repeat until stable.
		for (let changed = true; changed; ) {
			changed = false;
			const used = new Set();
			const defined = new Set();
			walk(tree, (node) => {
				if (node.type === 'footnoteReference') used.add('footnoteDefinition ' + node.identifier);
				else if (/Reference$/.test(node.type)) used.add('definition ' + node.identifier);
			});
			walk(tree, (node) => {
				node.children?.forEach((child, index) => {
					if (child.type !== 'definition' && child.type !== 'footnoteDefinition') return;
					const key = child.type + ' ' + child.identifier;
					// Markdown uses the first definition of a name and ignores the later ones.
					if (used.has(key) && !defined.has(key)) return defined.add(key);
					node.children[index] = literal(child, source);
					changed = true;
				});
			});
		}
	};
}

// Every quote or list marker on a line opens one more nested block. A hundred of them is not
// writing: parsing takes seconds and then exhausts the stack, so such a message is shown as text.
const tooDeep = /^(?:[ \t]*(?:>|[-*+](?=[ \t])|\d{1,9}[.)](?=[ \t]))){100}/m;

const escapeHtml = (text) => text.replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);

// Figures that the page has already read are blob addresses, which DOMPurify leaves out by default.
const withBlobs = /^(?:(?:(?:f|ht)tps?|mailto|tel|callto|sms|cid|xmpp|matrix|blob):|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i;

function render(source, video, media, blobs) {
	const videos = video ? videoHandlers(defaultHandlers, media) : {};
	const handlers = {
		...videos,
		// A picture from a site not on the list is a link with a note, not a broken picture.
		...(media ? { image: (state, node) => media.allowed(node.url) ? defaultHandlers.image(state, node) : hiddenPicture(node, media) } : {}),
		// Raw HTML is never passed on as HTML. What is not a video player is shown as written.
		html: (state, node, parent) => videos.html?.(state, node, parent) ?? { type: 'text', value: node.value }
	};
	const html = String(
		unified()
			.use(remarkParse)
			.use(noHtmlBlocks)
			.use(remarkGfm)
			.use(remarkMath)
			.use(chatMath)
			.use(chatTree)
			.use(remarkRehype, { handlers })
			.use(rehypeKatex)
			.use(rehypeStringify)
			.processSync(displayBlocks(source))
	);

	return DOMPurify.sanitize(html, {
		USE_PROFILES: { html: true, mathMl: true },
		// KaTeX draws radicals and stretchy delimiters with SVG paths and lines.
		ADD_TAGS: ['svg', 'path', 'line'],
		ADD_ATTR: ['viewBox', 'preserveAspectRatio', 'd', 'x1', 'x2', 'y1', 'y2', 'stroke-width'],
		...(blobs ? { ALLOWED_URI_REGEXP: withBlobs } : {})
	});
}

/**
 * Parse markdown with LaTeX math to sanitized HTML. Never throws.
 *
 * @param {string} text - Markdown source (may contain $$...$$, $...$, \[...\] and \(...\) LaTeX).
 *   Any other value is converted to text first.
 * @param {{video?: boolean, sites?: string[], labels?: {hidden?: string, play?: string}, blobs?: boolean}} [options] - `video: true`
 *   turns video links and elements into players. `sites`, when given, is the list of outside sites
 *   whose pictures and video show; others become links, and YouTube links become players that load on a click.
 *   `blobs: true` also shows pictures that the page holds in memory.
 * @returns {string} Sanitized HTML with rendered math. If the message cannot be rendered, the
 *   escaped text inside `<pre class="chat-markdown-fallback">`.
 */
export function renderMarkdownWithMath(text, options) {
	if (text === null || text === undefined || text === '' || typeof window === 'undefined') return '';
	let source = '';
	try {
		source = typeof text === 'string' ? text : String((typeof text === 'object' && JSON.stringify(text)) || text);
		if (tooDeep.test(source)) throw new RangeError('Markdown nested too deeply');
		return render(source, Boolean(options?.video), mediaPolicy(options?.sites, options?.labels), Boolean(options?.blobs));
	} catch {
		// Whatever went wrong, the reader still gets the words.
		if (!source) try { source = String(text); } catch { /* Shown empty. */ }
		return '<pre class="chat-markdown-fallback" style="white-space:pre-wrap;overflow-wrap:anywhere">' +
			escapeHtml(source) + '</pre>';
	}
}
