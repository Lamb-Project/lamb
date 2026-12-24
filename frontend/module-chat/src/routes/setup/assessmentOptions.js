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

/**
 * @param {unknown} stored
 * @param {string} [timeZone]
 */
export function deadlineInput(stored, timeZone) {
    if (timeZone && typeof stored === 'string' && !/(?:Z|[+-]\d\d:?\d\d)$/i.test(stored)) {
        const wall = /^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d)/.exec(stored);
        return wall ? wall[1] + 'T' + wall[2] : '';
    }
    const date = readDeadline(stored);
    if (!date) return '';
    if (timeZone) {
        const parts = new Intl.DateTimeFormat('sv-SE', {
            timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
            hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
        }).formatToParts(date);
        const t = Object.fromEntries(parts.map(({type, value}) => [type, value]));
        return t.year + '-' + t.month + '-' + t.day + 'T' + t.hour + ':' + t.minute;
    }
    const [month, day, hour, minute] = [
        date.getMonth() + 1, date.getDate(), date.getHours(), date.getMinutes()
    ].map(n => String(n).padStart(2, '0'));
    return date.getFullYear() + '-' + month + '-' + day + 'T' + hour + ':' + minute;
}

/**
 * Preserve the original precision on an unchanged date. With a system
 * zone, the server resolves edits and rejects skipped local times.
 * @param {string} input
 * @param {unknown} [stored]
 * @param {string} [timeZone]
 */
export function submittedDeadline(input, stored, timeZone) {
    if (!input || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(input)) return '';
    if (input === deadlineInput(stored, timeZone)) {
        return typeof stored === 'string' ? stored : readDeadline(stored)?.toISOString() ?? '';
    }
    if (timeZone) return input;
    const date = readDeadline(input);
    return date && deadlineInput(input) === input ? date.toISOString() : '';
}

/**
 * Existing assessments without placement predate automatic assignment delivery.
 * Keep that behavior on a title-only edit. New activities use the server's first option.
 * @param {string} kind
 * @param {Record<string, any>} values
 * @param {string} [timeZone]
 * @returns {Record<string, any>}
 */
export function initialOptions(kind, values, timeZone) {
    const options = { ...values };
    if (kind === 'file_evaluation') {
        if (Object.hasOwn(options, 'deadline')) options.deadline = deadlineInput(options.deadline, timeZone);
        if (!['system_prompt', 'submission', 'none'].includes(options.assignment_to_evaluator)) {
            options.assignment_to_evaluator = 'none';
        }
    }
    return options;
}
