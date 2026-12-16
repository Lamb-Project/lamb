/**
 * Modal accessibility helpers: focus trap and focus restore.
 *
 * Usage:
 *   import { trapFocus, captureFocus, restoreFocus } from '$lib/utils/modalA11y.js';
 *
 *   // on open:  previous = captureFocus(); await tick(); trap = trapFocus(modalNode);
 *   // on close: trap?.destroy(); restoreFocus(previous);
 *
 * Or use the Svelte action `focusTrap` on the dialog container.
 */

const FOCUSABLE_SELECTOR = [
	'a[href]',
	'button:not([disabled])',
	'input:not([disabled]):not([type="hidden"])',
	'select:not([disabled])',
	'textarea:not([disabled])',
	'[tabindex]:not([tabindex="-1"])'
].join(', ');

/** @param {HTMLElement} el */
function isVisible(el) {
	return el.getClientRects().length > 0;
}

/** @param {HTMLElement} node */
function getFocusable(node) {
	return Array.from(node.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
		(/** @type {HTMLElement} */ el) => !el.hasAttribute('disabled') && isVisible(el)
	);
}

/**
 * Capture the currently focused element so it can be restored later.
 * @returns {HTMLElement|null}
 */
export function captureFocus() {
	const el = document.activeElement;
	return el instanceof HTMLElement ? el : null;
}

/**
 * Restore focus to a previously captured element.
 * @param {HTMLElement|null} el
 */
export function restoreFocus(el) {
	if (el && typeof el.focus === 'function') {
		el.focus();
	}
}

/**
 * Trap Tab/Shift+Tab focus within `node`.
 * @param {HTMLElement} node
 * @returns {{ destroy: () => void }}
 */
export function trapFocus(node) {
	/** @param {KeyboardEvent} event */
	function handleKeydown(event) {
		if (event.key !== 'Tab') return;

		const focusable = getFocusable(node);
		if (focusable.length === 0) {
			event.preventDefault();
			node.focus();
			return;
		}

		const first = focusable[0];
		const last = focusable[focusable.length - 1];
		const active = document.activeElement;

		if (event.shiftKey) {
			if (active === first || !node.contains(active)) {
				event.preventDefault();
				last.focus();
			}
		} else {
			if (active === last) {
				event.preventDefault();
				first.focus();
			}
		}
	}

	node.addEventListener('keydown', handleKeydown);
	return {
		destroy() {
			node.removeEventListener('keydown', handleKeydown);
		}
	};
}

/**
 * Svelte action: traps focus within the node while mounted.
 * Usage: <div use:focusTrap>...</div>
 * @param {HTMLElement} node
 */
export function focusTrap(node) {
	return trapFocus(node);
}
