// Translations for this LTI module app. lamb-0.8 builds the module apps next to svelte-app
// without the 1.0-alpha pnpm workspace, so this replaces the i18n part of @lamb/ui (same API).
const browser = typeof window !== 'undefined';
import { init, register, locale as svelteLocale, _, waitLocale } from 'svelte-i18n';

let isInitialized = false;

export const supportedLocales = ['en', 'es', 'ca', 'eu'];
export const fallbackLocale = 'en';

supportedLocales.forEach((lang) => {
	register(lang, () => import(`./locales/${lang}.json`));
});

/**
 * Keep a course preference local to this launch. Never write it into Creator.
 * @param {string|null} requested
 * @param {string|null} saved
 * @param {readonly string[]} languages
 */
export function studentLanguage(requested, saved, languages) {
	for (const tag of [requested, saved, ...languages]) {
		const code = tag?.trim().toLowerCase().split(/[-_]/)[0];
		if (code && supportedLocales.includes(code)) return code;
	}
	return fallbackLocale;
}

function getInitialLocale() {
	if (!browser) return fallbackLocale;
	let saved = null;
	try {
		saved = localStorage.getItem('lang');
	} catch {
		// A browser may deny storage to a page framed by another site, as an LMS frames this one.
	}
	const url = new URL(window.location.href);
	if (/\/student\/?$/.test(url.pathname)) {
		return studentLanguage(url.searchParams.get('lang'), saved, navigator.languages || [navigator.language]);
	}
	return saved && supportedLocales.includes(saved) ? saved : fallbackLocale;
}

export function setupI18n() {
	if (isInitialized) return;
	init({ fallbackLocale, initialLocale: getInitialLocale() });
	isInitialized = true;
}

/** @param {string} newLocale */
export function setLocale(newLocale) {
	if (!supportedLocales.includes(newLocale)) return;
	try {
		if (browser) localStorage.setItem('lang', newLocale);
	} catch {
		// Use the choice in this frame even when browser storage is unavailable.
	}
	svelteLocale.set(newLocale);
}

export { setupI18n as initI18n };
export { _, svelteLocale as locale, waitLocale };
