/** A document title inside Markdown. A backslash before a bracket would start a formula. @param {string} text */
const plain = text => text.replace(/[\\`*_<>#$!|~]/g, '\\$&').replace(/[[\]()]/g, sign => '&#' + sign.charCodeAt(0) + ';');

/**
 * An answer shows a figure of the course documents with a link such as ![A filter](figure:3fa9c21b77d0).
 * Give it an address and its source. Without an address, as while the answer arrives, the description stays.
 * @param {string} text
 * @param {{code:string,source:string}[]} [figures] those of the whole conversation
 * @param {(code: string) => string} [address]
 */
export function withFigures(text, figures = [], address) {
	if (!address) text = text.replace(/!\[[^\]]*(?:\](?:\((?:f(?:i(?:g(?:u(?:r(?:e(?::[0-9a-f]{0,12})?)?)?)?)?)?)?)?)?$/, '');
	return text.replace(/!\[([^\]]*)\]\(figure:([0-9a-f]{12})\)/g, (_link, words, code) => {
		const figure = address && figures.find(known => known.code === code);
		return figure ? '![' + words + '](' + address(code) + ') (' + plain(figure.source) + ')' : '[' + words + ']';
	});
}
