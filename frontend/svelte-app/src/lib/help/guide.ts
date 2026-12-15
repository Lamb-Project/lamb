import fallback from './help.md?raw';

// Let Vite enumerate trusted files. A locale never becomes a network request.
const guides = import.meta.glob<string>('./help_*.md', {
    query: '?raw', import: 'default', eager: true
});

export function guideFor(locale?: string | null, sources: Record<string, string> = guides) {
    const lang = locale?.toLowerCase().split(/[-_]/, 1)[0] || '';
    const local = /^[a-z]{2}$/.test(lang) ? sources['./help_' + lang + '.md'] : undefined;
    if (local?.trim()) return { lang, markdown: local };
    return { lang: 'en', markdown: fallback };
}
