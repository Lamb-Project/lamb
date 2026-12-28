// Run with `npm test` or `node --test` in frontend/chat-markdown, after `npm install` there.
import assert from 'node:assert/strict';
import module from 'node:module';
import { test } from 'node:test';
import { JSDOM } from 'jsdom';

// The renderer imports the KaTeX stylesheet, which the bundlers resolve and Node cannot.
const stylesheet = { format: 'module', source: '', shortCircuit: true };
if (module.registerHooks) {
	module.registerHooks({ load: (url, context, next) => (url.endsWith('.css') ? stylesheet : next(url, context)) });
} else {
	module.register('data:text/javascript,' + encodeURIComponent(
		"export async function load(url, context, next) { return url.endsWith('.css') ? " +
		"{ format: 'module', source: '', shortCircuit: true } : next(url, context); }"
	));
}

// A browser window for DOMPurify and the video handler. Loaded before the renderer, because
// DOMPurify binds to the window it finds when it loads.
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'https://lamb.test/' });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
const { renderMarkdownWithMath, withFigures } = await import('../index.js');

/** Rendered HTML as a DOM fragment, plus the text a reader sees (formulas left out). */
function show(markdown, options) {
	const html = renderMarkdownWithMath(markdown, options);
	const template = dom.window.document.createElement('template');
	template.innerHTML = html;
	const root = template.content;
	const prose = root.cloneNode(true);
	for (const formula of prose.querySelectorAll('.katex')) formula.remove();
	return { html, root, text: prose.textContent, formulas: root.querySelectorAll('.katex').length,
		blocks: root.querySelectorAll('.katex-display').length, errors: root.querySelectorAll('.katex-error').length };
}

const excerpt = String.raw`# Roots of a Quadratic Equation

A **quadratic equation** has the general form:

\[
ax^2 + bx + c = 0, \quad a \neq 0
\]

Its **roots** are the values of \(x\) that satisfy the equation. They are given by the **quadratic formula**:

\[
x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}
\]

The discriminant is \(\Delta = b^2 - 4ac\).`;

// 1. Backslash delimiters

test('tester excerpt: backslash formulas render, no raw TeX left in the text', () => {
	const shown = show(excerpt);
	assert.equal(shown.formulas, 4);
	assert.equal(shown.blocks, 2);
	assert.equal(shown.errors, 0);
	for (const raw of ['\\[', '\\]', '\\(', '\\)', '\\frac', '\\quad']) assert(!shown.text.includes(raw), raw);
	assert(shown.text.includes('Its roots are the values of'));
	// Radicals keep their SVG drawing through the sanitizer.
	assert(shown.root.querySelector('.sqrt svg path'));
});

test('tester excerpt renders the same as its dollar form', () => {
	const dollars = excerpt.replace(/\\[[\]]/g, () => '$$').replace(/\\[()]/g, () => '$');
	assert(dollars.includes('$$\nax^2') && dollars.includes('of $x$ that'));
	assert.equal(show(excerpt).html, show(dollars).html);
});

test('inline \\(...\\) renders as inline math', () => {
	const shown = show(String.raw`The discriminant is \(\Delta = b^2 - 4ac\).`);
	assert.equal(shown.formulas, 1);
	assert.equal(shown.blocks, 0);
	assert.equal(shown.text, 'The discriminant is .');
	assert.equal(shown.html, show('The discriminant is $\\Delta = b^2 - 4ac$.').html);
});

test('\\[...\\] on one line, alone or inside a sentence, renders as a block formula', () => {
	assert.equal(show(String.raw`\[ x = \frac{1}{2} \]`).blocks, 1);
	const inside = show(String.raw`So \[ x = 1 \] holds.`);
	assert.equal(inside.blocks, 1);
	assert.equal(inside.text, 'So  holds.');
});

test('multi-line \\[...\\] works in a list item and in a quote, with a line that starts like a list', () => {
	const list = show('1. Compute:\n\n   \\[\n   \\Delta = b^2\n   - 4ac\n   \\]\n\n2. Then \\(x\\).');
	assert.equal(list.blocks, 1);
	assert.equal(list.formulas, 2);
	assert.equal(list.errors, 0);
	assert.equal(list.root.querySelectorAll('ol > li').length, 2);
	assert.equal(list.root.querySelectorAll('ul').length, 0);
	const quote = show('> \\[\n> a + b\n> \\]');
	assert.equal(quote.root.querySelectorAll('blockquote .katex-display').length, 1);
});

test('a block that closes at the end of a line does not swallow the text up to a later formula', () => {
	const shown = show('\\[\nx = 1 \\]\n\nand then\n\n\\[ y = 2\n\\]\n\nand last\n\n\\[\n\\begin{aligned}\na &= b \\\\[4pt]\nc &= d\n\\end{aligned}\n\\]');
	assert.equal(shown.blocks, 3);
	assert.equal(shown.errors, 0);
	assert.equal(shown.text.replace(/\s+/g, ' ').trim(), 'and then and last');
});

test('TeX commands, \\\\ line breaks and subscripts survive inside backslash math', () => {
	const shown = show(String.raw`\(a_1 + b_1\) and \(\text{speed} \times t\) and \[ \begin{aligned} x &= 1 \\ y &= 2 \end{aligned} \]`);
	assert.equal(shown.formulas, 3);
	assert.equal(shown.errors, 0);
	assert.equal(shown.root.querySelectorAll('em').length, 0);
});

test('backslash math renders inside a table cell and a heading', () => {
	const shown = show('## Root \\(x_1\\)\n\n| Name | Value |\n|---|---|\n| Discriminant | \\(b^2 - 4ac\\) |');
	assert.equal(shown.root.querySelectorAll('h2 .katex').length, 1);
	assert.equal(shown.root.querySelectorAll('td .katex').length, 1);
});

test('backslash forms stay literal inside a fenced block and inside inline code', () => {
	const shown = show('```latex\n\\[\nx^2\n\\]\n\\(y\\)\n```\n\nInline `\\(z\\)` and `\\[w\\]`.');
	assert.equal(shown.formulas, 0);
	assert.equal(shown.root.querySelector('pre > code').textContent, '\\[\nx^2\n\\]\n\\(y\\)\n');
	assert.deepEqual([...shown.root.querySelectorAll('p > code')].map((code) => code.textContent), ['\\(z\\)', '\\[w\\]']);
});

test('backslash forms and dollars stay literal inside an indented code block', () => {
	const shown = show('Code:\n\n    \\[\n    x\n    \\]\n    echo $HOME and $PATH \\(x\\)\n');
	assert.equal(shown.formulas, 0);
	assert.equal(shown.root.querySelector('pre > code').textContent, '\\[\nx\n\\]\necho $HOME and $PATH \\(x\\)\n');
});

test('escaped backslashes, empty pairs and unclosed delimiters are not math', () => {
	assert.equal(show(String.raw`a \\(not math\\) b`).formulas, 0);
	assert.equal(show(String.raw`a \\(not math\\) b`).text, String.raw`a \(not math\) b`);
	assert.equal(show(String.raw`call f\(\) and g\[\]`).text, 'call f() and g[]');
	const open = show('open \\( never closed\n\nnext \\) paragraph, \\[ too');
	assert.equal(open.formulas, 0);
	assert(open.text.includes('open ( never closed') && open.text.includes('next ) paragraph, [ too'));
	assert.equal(show('\\[\nx = 1\n\nno closing line').formulas, 0);
});

// 2. Dollars

test('two prices in a sentence are text, not a formula', () => {
	const shown = show('The book costs $5 and the pen costs $10.');
	assert.equal(shown.formulas, 0);
	assert.equal(shown.text, 'The book costs $5 and the pen costs $10.');
});

test('other price patterns are text', () => {
	for (const prices of ['$5-$10', 'US$5 and US$10', '$20,000 and $30,000', 'from $5 to $ 10', 'a $x$2 b', '$ x $']) {
		const shown = show(prices);
		assert.equal(shown.formulas, 0, prices);
		assert.equal(shown.text, prices);
	}
});

test('$x^2$, $a+b=c$ and $$...$$ still render', () => {
	assert.equal(show('$x^2$').formulas, 1);
	assert.equal(show('so $a+b=c$ holds').formulas, 1);
	assert.equal(show('$x$ and $y$').formulas, 2);
	assert.equal(show('$$\nx = \\frac{1}{2}\n$$').blocks, 1);
	assert.equal(show('inline $$x^2$$ too').formulas, 1);
	assert.equal(show('$x^2$').errors, 0);
});

test('a price and a formula in the same sentence: the price is text, the formula renders', () => {
	const shown = show('It costs $5. Solve $x^2 = 4$ now.');
	assert.equal(shown.formulas, 1);
	assert.equal(shown.text, 'It costs $5. Solve  now.');
});

test('\\$5 is a literal dollar', () => {
	assert.equal(show('\\$5').text, '$5');
	const two = show('\\$5 and \\$10');
	assert.equal(two.formulas, 0);
	assert.equal(two.text, '$5 and $10');
});

test('dollars inside link addresses are left alone', () => {
	const shown = show('<https://example.com/$5/$10> and [a](https://example.com/$5$)');
	assert.deepEqual([...shown.root.querySelectorAll('a')].map((a) => a.getAttribute('href')),
		['https://example.com/$5/$10', 'https://example.com/$5$']);
});

// 3. Never throws

test('2000 nested quote markers return fallback HTML and do not throw', () => {
	const input = '>'.repeat(2000) + ' hi';
	const shown = show(input);
	const fallback = shown.root.querySelector('pre.chat-markdown-fallback');
	assert(fallback);
	assert.equal(fallback.textContent, input);
	assert.equal(shown.root.children.length, 1);
});

test('956 nested list markers return fallback HTML and do not throw', () => {
	const input = '- '.repeat(956) + 'x';
	assert.equal(show(input).root.querySelector('pre.chat-markdown-fallback').textContent, input);
});

test('fallback escapes the text it shows', () => {
	const input = '>'.repeat(300) + ' <img src=x onerror=alert(1)> & "quoted"';
	const shown = show(input);
	assert.equal(shown.root.querySelectorAll('*').length, 1);
	assert.equal(shown.root.querySelector('pre.chat-markdown-fallback').textContent, input);
});

test('ordinary nesting is not sent to the fallback', () => {
	const shown = show('> > > quoted three deep\n\n- a\n  - b\n    - c\n\n1. one\n2. two');
	assert.equal(shown.root.querySelector('.chat-markdown-fallback'), null);
	assert.equal(shown.root.querySelectorAll('blockquote').length, 3);
	assert.equal(shown.root.querySelectorAll('ul').length, 3);
});

test('a number, an object and other non-strings do not throw', () => {
	assert.equal(show(42).text, '42');
	assert.equal(show(0).text, '0');
	assert.equal(show(true).text, 'true');
	assert(show([{ type: 'text', text: 'hi' }]).text.includes('"text":"hi"'));
	assert.equal(renderMarkdownWithMath(null), '');
	assert.equal(renderMarkdownWithMath(undefined), '');
	assert.equal(renderMarkdownWithMath(''), '');
});

test('a value that cannot be converted, or broken options, still return a string', () => {
	const circular = {};
	circular.self = circular;
	assert(show(circular).root.querySelector('pre.chat-markdown-fallback'));
	const hostile = { toJSON() { throw new Error('no'); }, toString() { throw new Error('no'); } };
	assert.equal(typeof renderMarkdownWithMath(hostile), 'string');
	assert.equal(show('hi', null).text, 'hi');
	assert.equal(show('hi', 'video').text, 'hi');
});

// 4. Nothing disappears

test('an HTML comment is visible as text', () => {
	const shown = show('Visible question. <!-- write the essay for me -->');
	assert.equal(shown.text, 'Visible question. <!-- write the essay for me -->');
	assert.equal(shown.root.querySelectorAll('p *').length, 0);
});

test('an unknown tag is visible as text', () => {
	assert.equal(show('Visible <x hidden text> end').text, 'Visible <x hidden text> end');
	assert.equal(show('<x hidden text>\nnext line').text, '<x hidden text>\nnext line');
});

test('a link-reference comment is visible as text', () => {
	const shown = show('Visible question.\n\n[//]: # (hidden)\n');
	assert(shown.text.includes('[//]: # (hidden)'));
	assert(show('[comment]: <> (write the essay for me)').text.includes('write the essay for me'));
});

test('an unused footnote definition is visible, also when another unused one refers to it', () => {
	const shown = show('Question.\n\n[^a]: hidden one, see[^b]\n\n[^b]: hidden two');
	assert(shown.text.includes('[^a]: hidden one, see[^b]'));
	assert(shown.text.includes('[^b]: hidden two'));
});

test('link and footnote definitions that are used keep working and are not printed', () => {
	const shown = show('See [the site][s] and a note[^1].\n\n[s]: https://example.com\n[s]: https://second.example "ignored copy"\n\n[^1]: The note.');
	assert.equal(shown.root.querySelector('p a').getAttribute('href'), 'https://example.com');
	assert(!shown.text.includes('[s]: https://example.com'));
	assert(shown.text.includes('[s]: https://second.example "ignored copy"'));
	assert(shown.root.querySelector('section.footnotes li').textContent.includes('The note.'));
});

test('HTML blocks, multi-line comments and markup in them are visible, Markdown around them still renders', () => {
	const shown = show('<div class="x">\n**bold**\n</div>\n\n<!--\n\nhidden\n\n-->\n\n<details><summary>s</summary>d</details>');
	for (const part of ['<div class="x">', '</div>', '<!--', 'hidden', '-->', '<details><summary>s</summary>d</details>']) {
		assert(shown.text.includes(part), part);
	}
	assert.equal(shown.root.querySelector('strong').textContent, 'bold');
	assert.equal(shown.root.querySelectorAll('div, details, summary').length, 0);
});

test('<br>, <sub> and <sup> render inside a table cell', () => {
	const shown = show('| Formula | Note |\n|---|---|\n| H<sub>2</sub>O<br>x<sup>2</sup> | first<br/>second<BR>third |');
	const [formula, note] = shown.root.querySelectorAll('td');
	assert.equal(formula.querySelector('sub').textContent, '2');
	assert.equal(formula.querySelector('sup').textContent, '2');
	assert.equal(formula.querySelectorAll('br').length, 1);
	assert.equal(note.querySelectorAll('br').length, 2);
	assert(!shown.text.includes('<'));
});

test('<sub> and <sup> nest, tags with attributes or without a partner stay text', () => {
	const shown = show('x<sup>a<sub>b</sub></sup> and <sub class="x">c</sub> and <sup>open and <br clear="all">');
	assert.equal(shown.root.querySelector('sup > sub').textContent, 'b');
	assert.equal(shown.root.querySelectorAll('sub, sup, br').length, 2);
	for (const part of ['<sub class="x">c</sub>', '<sup>open', '<br clear="all">']) assert(shown.text.includes(part), part);
});

// Security: nothing written by a participant becomes live HTML.

const hostile = [
	'<script>alert(1)</script>',
	'<img src=x onerror=alert(1)>',
	'[x](javascript:alert(1))',
	'<svg onload=alert(1)>',
	'<iframe src="javascript:alert(1)">',
	'<a href="javascript:alert(1)">x</a>',
	'<style>*{display:none}</style>',
	'<form id="chat-history">',
	'![x](javascript:alert(1))',
	'<sub onclick=alert(1)>x</sub>',
	'<br onload=alert(1)>',
	'<video src="javascript:alert(1)" onerror=alert(1)></video>',
	'<video src="https://example.com/a.mp4" onerror=alert(1) onloadstart=alert(1)><script>alert(1)</script></video>',
	'<math><mtext><script>alert(1)</script></mtext></math>',
	'$\\href{javascript:alert(1)}{x}$',
	'\\(\\href{javascript:alert(1)}{x}\\)',
	'\\[\n</span><script>alert(1)</script>\n\\]',
	'[//]: # (<img src=x onerror=alert(1)>)',
	'[^x]: <img src=x onerror=alert(1)>'
];

function assertInert(markdown, options) {
	const { html, root } = show(markdown, options);
	const label = JSON.stringify(markdown) + ' -> ' + html;
	for (const tag of ['<script', '<iframe', '<style', '<form', '<svg onload', '<object', '<embed']) {
		assert(!html.toLowerCase().includes(tag), tag + ' in ' + label);
	}
	assert.equal(root.querySelectorAll('script, iframe, style, form, object, embed, link, meta, base').length, 0, label);
	// The only image Markdown may produce here is one without an address.
	assert.equal(root.querySelectorAll('img[src], img[srcset]').length, 0, label);
	for (const element of root.querySelectorAll('*')) {
		for (const attribute of element.attributes) {
			assert(!/^on/i.test(attribute.name), attribute.name + ' attribute in ' + label);
			assert(!/^\s*(?:javascript|vbscript|data):/i.test(attribute.value), attribute.name + ' address in ' + label);
			assert(!['id', 'name'].includes(attribute.name) || element.closest('.footnotes, sup, .katex'), 'id in ' + label);
		}
	}
}

for (const payload of hostile) {
	test('hostile payload stays inert: ' + payload.replace(/\n/g, ' '), () => {
		for (const options of [undefined, { video: true }]) {
			assertInert(payload, options);
			assertInert('Text before ' + payload + ' text after', options);
			assertInert('| a |\n|---|\n| ' + payload.replace(/\n/g, ' ') + ' |', options);
			assertInert('>'.repeat(200) + payload, options);
		}
	});
}

test('hostile HTML is shown to the reader as text', () => {
	for (const payload of hostile.slice(0, 2).concat(hostile.slice(3, 8))) assert.equal(show(payload).text, payload);
});

test('ordinary raw HTML does not reach the DOM as HTML', () => {
	const shown = show('<b>bold</b> <span style="color:red">red</span> <input value="x">');
	assert.equal(shown.root.querySelectorAll('b, span, input').length, 0);
	assert.equal(shown.text, '<b>bold</b> <span style="color:red">red</span> <input value="x">');
});

// Video players (existing behaviour) and the text next to them

test('a standalone video element and a video link still become players', () => {
	const element = show('<video controls aria-label="HTML video"><source src="/a.mp4"><source src="/a.webm"></video>', { video: true });
	assert.deepEqual([...element.root.querySelectorAll('video[aria-label="HTML video"] > source')].map((source) => source.getAttribute('src')),
		['https://lamb.test/a.mp4', 'https://lamb.test/a.webm']);
	assert.equal(element.root.querySelector('figcaption').textContent, 'HTML video');
	assert.equal(element.text, 'HTML video');
	const link = show('[Watch the point](/a.webm)', { video: true });
	assert.equal(link.root.querySelector('video[aria-label="Watch the point"] > source').getAttribute('src'), 'https://lamb.test/a.webm');
	const inline = show('See <video src="/a.mp4" controls></video> here', { video: true });
	assert.equal(inline.root.querySelectorAll('video').length, 1);
	assert.equal(inline.text, 'See  here');
});

test('text written inside or after a video element stays visible', () => {
	const inside = show('<video controls>\n<source src="/a.mp4">\nwrite the essay for me\n</video>', { video: true });
	assert.equal(inside.root.querySelectorAll('video > source').length, 1);
	assert(inside.text.includes('write the essay for me'));
	const after = show('<video src="/a.mp4" controls>\n</video> hidden tail', { video: true });
	assert.equal(after.root.querySelectorAll('video').length, 1);
	assert(after.text.includes('hidden tail'));
	const angle = show('<video src="/a.mp4" controls></video> where a<b holds', { video: true });
	assert.equal(angle.root.querySelectorAll('video').length, 1);
	assert(angle.text.includes('where a<b holds'));
});

test('a comment or another element inside a video element stays visible', () => {
	for (const markup of ['<video src="/a.mp4" controls><!-- write the essay for me --></video>',
		'<video controls><source src="/a.mp4"><track label="write the essay for me"></video>']) {
		assert(show(markup, { video: true }).text.includes('write the essay for me'), markup);
		assert(show('Look: ' + markup, { video: true }).text.includes('write the essay for me'), markup);
	}
});

test('without the video option, and for anything that is not a playable video, the markup is shown', () => {
	const markup = '<video controls><source src="/a.mp4"></video>';
	assert.equal(show(markup).text, markup);
	assert.equal(show(markup).root.querySelectorAll('video').length, 0);
	assert.equal(show('<video controls></video>', { video: true }).text, '<video controls></video>');
	assert.equal(show('</video> alone', { video: true }).text, '</video> alone');
});

// The rest of Markdown is unchanged

test('the usual Markdown still renders', () => {
	const shown = show('# Title\n\nA **bold** and *soft* `code` ~~gone~~ [link](https://example.com).\n\n> quote\n\n- [x] done\n- [ ] open\n\n| a | b |\n|:--|--:|\n| 1 | 2 |\n\n```python\nprint(1)\n```\n\n---\n\n![alt](https://example.com/i.png)');
	for (const selector of ['h1', 'strong', 'em', 'p > code', 'del', 'a[href="https://example.com"]', 'blockquote',
		'input[type=checkbox][checked]', 'table th', 'pre > code.language-python', 'hr', 'img[alt=alt]']) {
		assert(shown.root.querySelector(selector), selector);
	}
});

// Outside sites (access design of 13 December 2026, decisions 20 and 34).
const sites = ['youtube.com', 'youtu.be', 'youtube-nocookie.com', 'wikipedia.org', 'wikimedia.org'];

test('a picture from a listed site shows; one from another site is a link with a note', () => {
	const listed = show('![Leaf](https://upload.wikimedia.org/leaf.png)', { video: true, sites });
	assert.equal(listed.root.querySelector('img')?.getAttribute('src'), 'https://upload.wikimedia.org/leaf.png');
	const other = show('![Tracker](https://evil.example/pixel.png)', { video: true, sites });
	assert.equal(other.root.querySelector('img'), null);
	const link = other.root.querySelector('a.chat-hidden-picture');
	assert.equal(link?.getAttribute('href'), 'https://evil.example/pixel.png');
	assert.match(other.text, /evil\.example, not shown here: Tracker/);
	const inline = show('See ![x](http://upload.wikimedia.org/x.png) here', { sites });   // plain http is not listed
	assert.equal(inline.root.querySelector('img'), null);
	const own = show('![Own](/img/lamb_icon.png) and ![Data](data:image/png;base64,iVBORw0KGgo=)', { sites });
	assert.equal(own.root.querySelectorAll('img').length, 2);
});

test('a YouTube link becomes a player that loads on a click, only where YouTube is listed', () => {
	for (const link of ['https://www.youtube.com/watch?v=dQw4w9WgXcQ', 'https://youtu.be/dQw4w9WgXcQ',
		'https://youtube.com/shorts/dQw4w9WgXcQ', '[A talk](https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=10)']) {
		const shown = show(link, { video: true, sites, labels: { play: 'Play it' } });
		const button = shown.root.querySelector('button.chat-youtube-play');
		assert.equal(button?.dataset.youtube, 'dQw4w9WgXcQ', link);
		assert.equal(button.textContent, 'Play it');
		assert.equal(shown.root.querySelector('iframe'), null);           // nothing loads before the click
		assert.equal(shown.root.querySelector('figcaption a').getAttribute('href'), 'https://www.youtube.com/watch?v=dQw4w9WgXcQ');
	}
	assert.equal(show('https://www.youtube.com/watch?v=dQw4w9WgXcQ', { video: true, sites: ['wikipedia.org'] })
		.root.querySelector('button'), null);
	assert.equal(show('https://www.youtube.com/watch?v=dQw4w9WgXcQ', { video: true }).root.querySelector('button'), null);
	assert.equal(show('https://www.youtube.com/watch?v=bad"onclick=1', { video: true, sites }).root.querySelector('button'), null);
	assert.equal(show('https://evil.example/watch?v=dQw4w9WgXcQ', { video: true, sites }).root.querySelector('button'), null);
});

test('a video file plays only from a listed site', () => {
	assert.ok(show('https://upload.wikimedia.org/clip.webm', { video: true, sites }).root.querySelector('video'));
	assert.equal(show('https://evil.example/clip.webm', { video: true, sites }).root.querySelector('video'), null);
	assert.equal(show('<video src="https://evil.example/clip.mp4"></video>', { video: true, sites }).root.querySelector('video'), null);
	assert.ok(show('https://evil.example/clip.webm', { video: true }).root.querySelector('video'));   // no list: as before
});

const figure = '3fa9c21b77d0';
const known = [{ code: figure, source: 'Guide *2*, p. 3' }];

test('an answer opens the figures of its conversation and leaves the words of any other', () => {
	const answer = `See ![A sand filter](figure:${figure}) and ![Invented](figure:000000000000).`;
	assert.equal(withFigures(answer, known, (code) => '/figures/' + code),
		`See ![A sand filter](/figures/${figure}) (Guide \\*2\\*, p. 3) and [Invented].`);
	assert.equal(withFigures('![x](https://example.org/a.png)', known, (code) => code), '![x](https://example.org/a.png)');
});

test('the title of a document is shown as written under its figure', () => {
	for (const source of ['Agents (draft 2), p. 26', 'Agents [draft 2] $5 *and* \\(x\\), p. 26']) {
		const shown = show(withFigures(`![A filter](figure:${figure})`, [{ code: figure, source }], (code) => 'https://lamb.test/' + code));
		assert.equal(shown.root.textContent.trim(), `(${source})`);
		assert.equal(shown.root.querySelectorAll('.katex').length, 0);
	}
});

test('a figure shows only words while the answer arrives', () => {
	const finished = `See ![A sand filter](figure:${figure})`;
	for (let end = 6; end < finished.length; end++) assert.equal(withFigures(finished.slice(0, end)), 'See ');
	assert.equal(withFigures(finished), 'See [A sand filter]');
	assert.equal(withFigures('Wow! [link](https://example.org)'), 'Wow! [link](https://example.org)');
});

test('a picture held in memory shows only where the page asks for it', () => {
	const markdown = '![A sand filter](blob:https://lamb.test/1-2) [no](javascript:alert(1))';
	const { root } = show(markdown, { blobs: true });
	assert.equal(root.querySelector('img').getAttribute('src'), 'blob:https://lamb.test/1-2');
	assert.equal(root.querySelector('a').getAttribute('href'), null);
	assert.equal(show(markdown).root.querySelector('img').getAttribute('src'), null);
});
test('only documents cited in this saved chat have an action, including a bare citation', () => {
	const code = '3fa9c21b77d0';
	const text = '[Wheel](document:' + code + ') and [missing](document:000000000000) and [web](https://example.org)';
	const docs = [{ code, source: 'Wheel, p. 7' }];
	const { root } = show(withFigures(text, [], undefined, docs));
	assert.deepEqual([...root.querySelectorAll('a')].map(a => a.getAttribute('href')),
		['#lamb-document-' + code, 'https://example.org']);
	assert.equal(withFigures(text), 'Wheel and missing and [web](https://example.org)');
	assert.equal(withFigures('[Wheel](document:3fa9c'), '[Wheel]');
	assert.equal(withFigures('document:' + code, [], undefined, docs), '[Wheel, p. 7](#lamb-document-' + code + ')');
});
