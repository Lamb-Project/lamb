import { writable } from 'svelte/store';
import { apiJson } from './apiClient';
import { openTeam, type Team, type TeamSession } from '$lib/session/team';

export type Member = { id: number; display_name: string; kind: string; role: string; co_owner?: number; joined_at: number };
export type EventRecord = {
    id: number; created_at: number; member_id: number; display_name: string;
    event: string; resource: string | null; status: number;
};
type Overview = { can_create: boolean; teams: Team[] };
export type TeamDetail = Team & { members: Member[]; invitations: Array<{ activity_id: number; created_at: number }> };

export const teamChoices = writable<Team[]>([]);

export function listTeams(): Promise<Overview> {
    return apiJson('/teams');
}

export async function enterTeam(id: number) {
    const session: TeamSession = await apiJson('/teams/' + id + '/session', { method: 'POST' });
    openTeam(session);
}

// Preserve the administrator's return path if support ends during the request.
export function supportView(id: number, token: string): Promise<TeamSession> {
    return apiJson('/teams/' + id + '/session', {
        method: 'POST', skipAuth: true, headers: { Authorization: 'Bearer ' + token }, cache: 'no-store'
    });
}

export function createTeam(name: string): Promise<Team> {
    return apiJson('/teams', { method: 'POST', body: JSON.stringify({ name }) });
}

export function joinTeam(code: string): Promise<Team> {
    return apiJson('/teams/join', { method: 'POST', body: JSON.stringify({ code }) });
}

export function details(id: number): Promise<TeamDetail> {
    return apiJson('/teams/' + id);
}

export function changes(id: number, before?: number): Promise<EventRecord[]> {
    return apiJson('/teams/' + id + '/history' + (before ? '?before=' + before : ''));
}

export function invitation(id: number, revoke: boolean): Promise<{ code: string } | null> {
    return apiJson('/teams/' + id + '/invitation', { method: revoke ? 'DELETE' : 'POST' });
}

export function setCoOwner(id: number, member: number, enabled: boolean): Promise<null> {
    return apiJson('/teams/' + id + '/members/' + member + '/co-owner', {
        method: 'PUT', body: JSON.stringify({ enabled })
    });
}

export function removeMember(id: number, member: number): Promise<null> {
    return apiJson('/teams/' + id + '/members/' + member, { method: 'DELETE' });
}

export function teamSettings(org: string, enabled?: boolean): Promise<{ enabled: boolean }> {
    return apiJson('/admin/org-admin/settings/teams?org=' + encodeURIComponent(org),
        enabled === undefined ? {} : { method: 'PUT', body: JSON.stringify({ enabled }) });
}

export type DirectoryTeam = { team_id: number; name: string; member_count: number };
type DirectoryMember = { display_name: string; role: 'owner' | 'member' };
export type DirectoryPage = { rows: (DirectoryTeam | DirectoryMember)[]; total: number };

export async function directoryPage(org: string, token: string, team: number | undefined,
    search: string, offset: number, limit: number, signal: AbortSignal): Promise<DirectoryPage> {
    const params = new URLSearchParams({ org, limit: String(limit), offset: String(offset) });
    if (!team && search) params.set('search', search);
    const path = '/admin/org-admin/teams' + (team ? '/' + team + '/members' : '');
    const response = await apiJson(path + '?' + params, { token, signal, cache: 'no-store' });
    const page = response?.pagination, rows = response?.data;
    if (!Number.isSafeInteger(page?.total) || page.total < 0 || page.offset !== offset || page.limit !== limit
        || !Array.isArray(rows) || rows.length !== Math.max(0, Math.min(limit, page.total - offset))
        || !rows.every(row => team
            ? typeof row?.display_name === 'string' && ['owner', 'member'].includes(row.role)
            : typeof row?.name === 'string' && Number.isSafeInteger(row.team_id) && row.team_id > 0
                && Number.isSafeInteger(row.member_count) && row.member_count >= 0)) {
        throw new Error('Invalid Team directory response');
    }
    return { rows, total: page.total };
}
