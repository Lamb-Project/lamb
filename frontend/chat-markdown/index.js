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
 */

import { unified } from 'unified';
import remarkParse from 'remark-parse';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import remarkRehype, { defaultHandlers } from 'remark-rehype';
import { videoHandlers } from './video.js';
import rehypeKatex from 'rehype-katex';
import rehypeStringify from 'rehype-stringify';
import DOMPurify from 'dompurify';
import 'katex/dist/katex.min.css';

/**
 * Parse markdown with LaTeX math to sanitized HTML.
 *
 * @param {string} text - Markdown source (may contain $$...$$ and $...$ LaTeX)
 * @returns {string} Sanitized HTML with rendered math
 */
export function renderMarkdownWithMath(text, { video = false } = {}) {
	if (!text || typeof window === 'undefined') return '';

	const html = String(
		unified()
			.use(remarkParse)
			.use(remarkGfm)
			.use(remarkMath)
			.use(remarkRehype, video ? { handlers: videoHandlers(defaultHandlers) } : {})
			.use(rehypeKatex)
			.use(rehypeStringify)
			.processSync(text)
	);

	return DOMPurify.sanitize(html, {
		USE_PROFILES: { html: true, mathMl: true },
		// KaTeX draws radicals and stretchy delimiters with SVG paths and lines.
		ADD_TAGS: ['svg', 'path', 'line'],
		ADD_ATTR: ['viewBox', 'preserveAspectRatio', 'd', 'x1', 'x2', 'y1', 'y2', 'stroke-width'],
	});
}
