/**
 * The initial assessment form uses datetime-local. The grading editor can
 * also write epoch seconds. Students and teachers can be in different zones.
 * @param {unknown} stored
 * @returns {Date | null}
 */
function readDeadline(stored) {
    if (typeof stored !== 'number' && typeof stored !== 'string') return null;
    if (stored === '') return null;
    const value = typeof stored === 'number' && stored < 1e12 ? stored * 1000 : stored;
    const date = new Date(value);
    return Number.isFinite(date.getTime()) ? date : null;
}

/** @param {unknown} stored */
export function deadlineInput(stored) {
    const date = readDeadline(stored);
    if (!date) return '';
    const [month, day, hour, minute] = [
        date.getMonth() + 1, date.getDate(), date.getHours(), date.getMinutes()
    ].map(n => String(n).padStart(2, '0'));
    return date.getFullYear() + '-' + month + '-' + day + 'T' + hour + ':' + minute;
}

/**
 * Keep unchanged strings exactly, including legacy wall time without a zone.
 * We cannot recover the original time zone from an old wall time. New and
 * edited values identify one instant. Reject browser normalization over a
 * skipped local hour (e.g. 02:30 during the switch to summer time).
 * @param {string} input
 * @param {unknown} [stored]
 */
export function submittedDeadline(input, stored) {
    if (!input || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(input)) return '';
    if (input === deadlineInput(stored)) {
        return typeof stored === 'string' ? stored : readDeadline(stored)?.toISOString() ?? '';
    }
    const date = readDeadline(input);
    return date && deadlineInput(input) === input ? date.toISOString() : '';
}

/**
 * Existing assessments without placement predate automatic assignment delivery.
 * Keep that behavior on a title-only edit. New activities use the server's first option.
 * @param {string} kind
 * @param {Record<string, any>} values
 * @returns {Record<string, any>}
 */
export function initialOptions(kind, values) {
    const options = { ...values };
    if (kind === 'file_evaluation') {
        if (Object.hasOwn(options, 'deadline')) options.deadline = deadlineInput(options.deadline);
        if (!['system_prompt', 'submission', 'none'].includes(options.assignment_to_evaluator)) {
            options.assignment_to_evaluator = 'none';
        }
    }
    return options;
}
