/** @typedef {{provider:string, model:string, endpoint_id:string}} Destination */
/** @typedef {'window'|'operating_limit'|'output_reserve'|'reasoning_reserve'} Count */
/** @typedef {Destination & Record<Count, number|null>} Budget */

/** @param {Destination} target */
export function emptyBudget(target) {
    return {...target, window:null, operating_limit:null, output_reserve:3072, reasoning_reserve:1024};
}

/** @param {Budget} current @param {Count} name @param {number|null} value */
export function updateBudget(current, name, value) {
    const next = {...current, [name]:value};
    if (name === 'window' && current.operating_limit === current.window) next.operating_limit = value;
    return next;
}

/** @param {Budget|null} budget @param {Destination} target */
export function budgetIssue(budget, target) {
    if (!budget) return '';
    if (!target.endpoint_id || !target.model || target.provider !== budget.provider ||
            target.endpoint_id !== budget.endpoint_id || target.model !== budget.model) return 'contextChanged';
    const {window, operating_limit, output_reserve, reasoning_reserve} = budget;
    if (window === null || operating_limit === null || output_reserve === null || reasoning_reserve === null ||
            ![window, operating_limit, output_reserve, reasoning_reserve].every(Number.isSafeInteger)) return 'contextIntegers';
    if (window < 32768) return 'contextMinimum';
    if (operating_limit < 1 || operating_limit > window) return 'contextOperatingError';
    if (output_reserve < 1 || reasoning_reserve < 0 ||
            output_reserve + reasoning_reserve >= operating_limit) return 'contextReserveError';
    return '';
}
