/** Map a LEGATUS link to the same assistant tab on initial and subsequent navigation. */
export function assistantTab(requested: string | null, inTeam: boolean):
    'properties' | 'tests' | 'chat' | 'edit' | 'analytics' | 'analysis' | undefined {
    switch (requested) {
        case 'properties':
        case 'tests':
        case 'chat':
        case 'edit':
            return requested;
        case 'activity':
            return inTeam ? 'properties' : 'analytics';
        case 'analysis':
            return inTeam ? 'properties' : 'analysis';
        default:
            return undefined;
    }
}
