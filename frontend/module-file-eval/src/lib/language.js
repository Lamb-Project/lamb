// An LMS frame may deny the localStorage getter, a read, or just a write.
// A language preference must never block the activity or change its launch.
export const supportedLocales = ['en', 'es', 'ca', 'eu'];
export const fallbackLocale = 'en';

/**
 * @param {string | null} requested
 * @param {() => string | null} read
 */
export function languageForLaunch(requested, read) {
	const code = requested?.toLowerCase();
	if (code && supportedLocales.includes(code)) return code;
	try {
		const saved = read();
		if (saved && supportedLocales.includes(saved)) return saved;
	} catch {
		// In a restricted frame there may be no stored preference.
	}
	return fallbackLocale;
}

/**
 * @param {string} language
 * @param {(code: string) => unknown} apply
 * @param {(code: string) => void} remember
 */
export function applyLanguage(language, apply, remember) {
	if (!supportedLocales.includes(language)) return;
	apply(language);
	try {
		remember(language);
	} catch {
		// Keep the choice in memory for the current launch.
	}
}
