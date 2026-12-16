// Translations for this LTI module app. lamb-0.8 builds the module apps next to svelte-app
// without the 1.0-alpha pnpm workspace, so this replaces the i18n part of @lamb/ui (same API).
const browser = typeof window !== 'undefined';
import { init, register, locale as svelteLocale, _, waitLocale } from 'svelte-i18n';

import { languageForLaunch, applyLanguage, supportedLocales, fallbackLocale } from './language.js';
export { supportedLocales, fallbackLocale };

let isInitialized = false;

supportedLocales.forEach((lang) => {
	register(lang, () => import(`./locales/${lang}.json`));
});

function getInitialLocale() {
	if (!browser) return fallbackLocale;
	return languageForLaunch(new URLSearchParams(window.location.search).get('lang'),
		() => window.localStorage.getItem('lang'));
}

export function setupI18n() {
	if (isInitialized) return;
	init({ fallbackLocale, initialLocale: getInitialLocale() });
	isInitialized = true;
}

/** @param {string} newLocale */
export function setLocale(newLocale) {
	applyLanguage(newLocale, code => svelteLocale.set(code), code => {
		if (browser) window.localStorage.setItem('lang', code);
	});
}

export { setupI18n as initI18n };
export { _, svelteLocale as locale, waitLocale };
