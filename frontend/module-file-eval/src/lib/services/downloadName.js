/**
 * The exact file name of a download, else the plain one that older clients read, else the fallback.
 * @param {string | null} disposition Content-Disposition header
 * @param {string} [fallback]
 */
export function downloadName(disposition, fallback = 'download') {
	const exact = disposition?.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
	if (exact) return decodeURIComponent(exact);
	return disposition?.match(/filename="?([^";]+)"?/)?.[1] || fallback;
}
