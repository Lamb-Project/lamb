/** @typedef {(key:string, fallback:string) => string} Translate */

/**
 * Translate only LAMB's built-in labels. Third-party modules, new fields and
 * provider-supplied values must keep their own text. Never change posted values.
 * @param {string} kind
 * @param {Record<string, any>} field
 * @param {Translate} translate
 * @returns {Record<string, any>}
 */
export function setupField(kind, field, translate) {
    const { name, options } = field;
    const known = (kind === 'chat' && name === 'identify_chat_originator')
        || (kind === 'llm_access' && ['title','pool_tokens','slot_tokens','total_tokens'].includes(name))
        || (kind === 'file_evaluation' && [
            'title','description','assignment_to_evaluator','submission_type',
            'max_group_size','deadline','language'
        ].includes(name));
    if (!known) return field;
    const key = kind + '_' + name;
    /** @type {Record<string, any>} */
    const localized = { ...field, label: translate(key, field.label) };
    const choices = name === 'assignment_to_evaluator' ? ['system_prompt','submission','none']
        : name === 'submission_type' ? ['individual','group'] : [];
    if (choices.length && Array.isArray(options)) {
        localized.options = options.map(option => choices.includes(option.value)
            ? { ...option, label: translate(key + '_' + option.value, option.label) }
            : option);
    }
    return localized;
}

/**
 * @param {{ name: string, [key: string]: any }} mod
 * @param {Translate} translate
 */
export function setupKind(mod, translate) {
    if (!['chat','file_evaluation','llm_access'].includes(mod.name)) return mod;
    return {
        ...mod,
        display_name: mod.name === 'file_evaluation' ? mod.display_name
            : translate(mod.name + '_name', mod.display_name),
        description: translate(mod.name + '_about', mod.description)
    };
}
