import { writable } from 'svelte/store';
import { apiJson } from './apiClient';
import { openTeam, type Team, type TeamSession } from '$lib/session/team';

export type Member = { id: number; display_name: string; kind: string; role: string; joined_at: number };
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

export function removeMember(id: number, member: number): Promise<null> {
    return apiJson('/teams/' + id + '/members/' + member, { method: 'DELETE' });
}

export function teamSettings(org: string, enabled?: boolean): Promise<{ enabled: boolean }> {
    return apiJson('/admin/org-admin/settings/teams?org=' + encodeURIComponent(org),
        enabled === undefined ? {} : { method: 'PUT', body: JSON.stringify({ enabled }) });
}
