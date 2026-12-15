import { tick } from 'svelte';

/** @type {HTMLElement[]} */
const active = [];

/**
 * Action for the flat forms in Library dialogs. Re-read controls after
 * switching an import type or disabling a form during a request.
 * @param {HTMLElement} panel
 * @param {{opener: HTMLElement|null, first: string}|undefined} options
 */
export function modalFocus(panel, options) {
    if (!options) return;
    const doc = panel.ownerDocument;
    const { first: preferred } = options;
    const opener = options.opener ?? doc.activeElement;
    active.push(panel);
    const top = () => active.at(-1) === panel && panel.isConnected;
    const controls = () => Array.from(panel.querySelectorAll('button,input,textarea,select,a[href],[tabindex]'))
        .filter(el => el instanceof HTMLElement)
        .filter(el => el.tabIndex >= 0 && !el.matches(':disabled, input[type=hidden]')
            && !el.closest('[hidden], [inert], [aria-hidden=true]') && getComputedStyle(el).display !== 'none'
            && getComputedStyle(el).visibility !== 'hidden');

    function enter() {
        const items = controls();
        (items.find(el => el.matches(preferred)) ?? items[0] ?? panel).focus();
    }

    /** @param {KeyboardEvent} event */
    function cycle(event) {
        if (!top() || event.key !== 'Tab' || event.defaultPrevented || event.ctrlKey || event.altKey || event.metaKey) return;
        const items = controls();
        const first = items[0] ?? panel;
        const last = items.at(-1) ?? panel;
        const current = doc.activeElement;
        if (!items.some(item => item === current) || current === (event.shiftKey ? first : last)) {
            event.preventDefault();
            (event.shiftKey ? last : first).focus();
        }
    }

    function contain() {
        if (top() && !panel.contains(doc.activeElement)) enter();
    }

    // Some browsers leave focus on the document when the focused input is disabled.
    const changes = new MutationObserver(contain);
    changes.observe(panel, { childList: true, subtree: true, attributes: true, attributeFilter: ['disabled', 'hidden'] });
    doc.addEventListener('keydown', cycle);
    doc.addEventListener('focusin', contain);
    enter();

    return {
        destroy() {
            changes.disconnect();
            doc.removeEventListener('keydown', cycle);
            doc.removeEventListener('focusin', contain);
            const wasTop = active.at(-1) === panel;
            active.splice(active.indexOf(panel), 1);
            if (wasTop && opener instanceof HTMLElement && opener.isConnected &&
                (doc.activeElement === doc.body || panel.contains(doc.activeElement))) {
                opener.focus({preventScroll:true});
            }
        },
    };
}

/** A deleted row or a refreshed list can replace the opener. Respect any new focus.
 * @param {() => HTMLElement | undefined} getTarget
 */
export async function focusAfterRefresh(getTarget) {
    await tick();
    if (document.activeElement === document.body) getTarget()?.focus({preventScroll:true});
}
