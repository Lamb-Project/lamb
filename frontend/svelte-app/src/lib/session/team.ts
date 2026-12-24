import { browser } from '$app/environment';
import { base } from '$app/paths';
import { getApiUrl } from '$lib/config';

export type Team = {
    team_id: number;
    name: string;
    organization_id: number;
    organization_name: string;
    member_id: number;
    role: 'owner' | 'member';
};

export type TeamSession = {
    token: string;
    team: Omit<Team, 'member_id'> & { display_name: string } & (
        { kind: 'student'; member_id: null; student_id: number; activity_id: number }
        | { kind: 'instructor' | 'creator'; member_id: number }
    );
    email: string;
    personal: boolean;
    support?: true;
    expires_at: number;
};

const key = 'lamb-team-v1';

function valid(value: TeamSession | null): value is TeamSession {
    if (!value) return false;
    const pattern = value.support === true ? /^lwt_[\w-]{43}\.[a-f0-9]{32}$/ : /^lwt_[\w-]{43}$/;
    return pattern.test(value.token) && !!value.team?.team_id
        && (value.team.kind === 'student'
            ? !!value.team.student_id && !!value.team.activity_id && !value.personal
            : !!value.team.member_id)
        && typeof value.personal === 'boolean'
        && Number.isSafeInteger(value.expires_at) && !!value.email?.endsWith('@lamb-team.invalid');
}

function stored(): TeamSession | null {
    if (!browser || typeof sessionStorage === 'undefined') return null;
    try {
        // A fresh personal LTI launch always replaces a workspace in this tab.
        if (new URL(window.location.href).searchParams.has('token')) {
            sessionStorage.removeItem(key);
            return null;
        }
        const parsed = JSON.parse(sessionStorage.getItem(key) || 'null');
        return valid(parsed) ? parsed : null;
    } catch { return null; }
}

// The context is fixed for this document. Entering and leaving each start a new one.
// A late request from an old page can never inherit a different workspace's token.
export const workspace = stored();
export const teamMember = workspace?.team.role === 'member';

export function activeToken(): string | null {
    return workspace?.token ?? (browser ? localStorage.getItem('userToken') : null);
}

export function activeEmail(): string | null {
    return workspace?.email ?? (browser ? localStorage.getItem('userEmail') : null);
}

export function teamUser(session: TeamSession) {
    const { team, token, email } = session;
    const data = {
        token, email, id: team.team_id, user_id: team.team_id, name: team.display_name,
        role: 'user', user_type: 'creator', organization_role: 'member',
        organization: { id: team.organization_id, name: team.organization_name }
    };
    return { token, email, name: team.display_name, data };
}

export function workspacePath(path: string) {
    return ['assistants', 'evaluaitor', 'knowledgebases', 'notepads', 'libraries', 'prompt-templates']
        .includes(path.slice(base.length).split('/')[1]);
}

export function openTeam(session: TeamSession) {
    if (!valid(session) || session.expires_at * 1000 <= Date.now()) throw Error('Team session unavailable');
    sessionStorage.setItem(key, JSON.stringify(session));
    window.location.assign(base + '/assistants');
}

let leaving = false;

export function leaveTeam() {
    if (!workspace || leaving) return;
    leaving = true;
    sessionStorage.removeItem(key);
    void fetch(getApiUrl('/teams/session'), {
        method: 'DELETE', headers: { Authorization: 'Bearer ' + workspace.token }, keepalive: true
    }).catch(() => {});
    window.location.replace(base + (workspace.support ? '/assistants' : workspace.personal ? '/teams' : '/teams?closed=1'));
}

export async function checkTeam() {
    if (!workspace) return true;
    if (Date.now() < 1000 * workspace.expires_at) {
        const response = await fetch(getApiUrl('/teams/session'), {
            cache: 'no-store', headers: { Authorization: 'Bearer ' + workspace.token }
        });
        if (response.ok) {
            const profile: TeamSession = await response.json();
            const sameActor = profile.team.kind === 'student'
                ? workspace.team.kind === 'student' && profile.team.student_id === workspace.team.student_id
                    && profile.team.activity_id === workspace.team.activity_id
                : profile.team.kind === workspace.team.kind && profile.team.member_id === workspace.team.member_id;
            if (sameActor && profile.team.team_id === workspace.team.team_id
                && profile.team.role === workspace.team.role && profile.email === workspace.email
                && profile.support === workspace.support) return true;
        } else if (response.status >= 500) throw Error('Team service unavailable');
    }
    leaveTeam();
    return false;
}
