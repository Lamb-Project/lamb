import { getUses } from '$lib/services/libraryService';

/** What a removal would affect, for its confirmation. */
export function usedBy() {
    let found = $state(/** @type {{ knowledge_bases: string[], others: number } | null} */ (null));
    let failed = $state(false);
    let request = 0;
    return {
        /** @param {string} library @param {string} [item] */
        async check(library, item) {
            const mine = ++request;
            found = null;
            failed = false;
            try {
                const answer = await getUses(library, item);
                if (mine === request) found = answer;
            } catch {
                if (mine === request) failed = true;
            }
        },
        /** @param {(key: string, options?: { values: Record<string, string | number> }) => string} translate */
        text(translate) {
            if (failed) return translate('libraries.uses.unknown');
            return [
                found?.knowledge_bases.length && translate('libraries.uses.mine', { values: { names: found.knowledge_bases.join(', ') } }),
                found?.others && translate('libraries.uses.others', { values: { count: found.others } })
            ].filter(Boolean).join(' ');
        }
    };
}
