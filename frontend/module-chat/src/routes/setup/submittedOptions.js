import { submittedDeadline } from './assessmentOptions.js';

/**
 * Submit only the options currently declared by this activity. Existing
 * configuration may also contain module bookkeeping and fields from old forms.
 *
 * @param {string} kind
 * @param {Array<{name: string}>} fields
 * @param {Record<string, any>} values
 * @param {number[]} assistants
 * @param {{activity_type: string, chat_visibility_enabled?: boolean, setup_config?: Record<string, any>} | null} [existing]
 * @param {string} [timeZone]
 * @returns {Record<string, any>}
 */
export function submittedOptions(kind, fields, values, assistants, existing, timeZone) {
    /** @type {Record<string, any>} */
    const result = {};
    for (const { name } of fields) {
        if (kind === 'file_evaluation' && name === 'max_group_size' && values.submission_type !== 'group') continue;
        if (Object.hasOwn(values, name) && values[name] != null) result[name] = values[name];
    }
    if (kind === 'file_evaluation' && Object.hasOwn(result, 'deadline')) {
        const previous = existing?.activity_type === kind ? existing?.setup_config?.deadline : undefined;
        result.deadline = submittedDeadline(result.deadline, previous, timeZone);
    }
    if (existing?.activity_type === kind) {
        if (typeof existing.chat_visibility_enabled === 'boolean') {
            result.chat_visibility_enabled = existing.chat_visibility_enabled;
        }
        // Keep the historical evaluator only if the teacher still selected it.
        if (kind === 'file_evaluation' && assistants.includes(Number(values.evaluator_id))) {
            result.evaluator_id = values.evaluator_id;
        }
    }
    return result;
}
