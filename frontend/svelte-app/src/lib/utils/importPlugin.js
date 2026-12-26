const PLAIN = new Set(['txt', 'md', 'html', 'htm', 'srt', 'vtt']);

/**
 * The import plugin for a file that a teacher uploads to a Library.
 * @param {{ name: string }} file
 */
export function pluginForFile(file) {
	return PLAIN.has(file.name.split('.').pop()?.toLowerCase() || '') ? 'simple_import' : 'markitdown_import';
}
