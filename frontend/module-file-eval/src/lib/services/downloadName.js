/**
 * The exact file name of a download, else the plain one that older clients read, else the fallback.
 * A file name can itself contain semicolons or look like a parameter, so quoted text is read whole.
 * @param {string | null} disposition Content-Disposition header
 * @param {string | null} [fallback]
 */
export function downloadName(disposition, fallback) {
	/** @type {Record<string, string>} */
	const fields = {};
	for (const [, name, value] of (disposition || '').matchAll(/;\s*([\w*]+)\s*=\s*("(?:\\.|[^"\\])*"|[^;]*)/g)) {
		fields[name.toLowerCase()] ??= value.trim();
	}
	const exact = fields['filename*']?.match(/^UTF-8''(.+)$/i)?.[1];
	if (exact) {
		try {
			return decodeURIComponent(exact);
		} catch {
			// A damaged name must not block the download.
		}
	}
	return fields.filename?.replace(/^"(.*)"$/, '$1').replace(/\\(.)/g, '$1') || fallback || 'download';
}
