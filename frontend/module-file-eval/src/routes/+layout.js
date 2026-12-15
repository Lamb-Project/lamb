import { browser } from '$app/environment';
import { setupI18n, setLocale, waitLocale } from '$lib/i18n.js';
import { languageForLaunch } from '$lib/language.js';

export const ssr = false;
export const prerender = false;

/** @type {import('./$types').LayoutLoad} */
export const load = async ({ url }) => {
	setupI18n();

	if (browser) {
		setLocale(languageForLaunch(url.searchParams.get('lang'), () => window.localStorage.getItem('lang')));
	}

	await waitLocale();

	return {};
};
