/** The dashboard and its export must keep exactly the same activity and assistant. */
export function dashboardUrl(segment: string, token: string, resource: string, assistant = '', page?: number) {
    const params = new URLSearchParams({ token, resource_link_id: resource });
    if (assistant) params.set('assistant_id', assistant);
    if (page !== undefined) {
        params.set('page', String(page));
        params.set('per_page', String(pageSize));
    }
    return '/lamb/v1/lti/dashboard/' + segment + '?' + params;
}

/** Creator puts the number of the account before the name (``12_tutor``). It stays only when two names would be equal. */
export function shownName(name: string, all: string[] = []) {
    const short = (value: string) => value.replace(/^\d+_(?=.)/, '');
    return all.filter((other) => short(other) === short(name)).length > 1 ? name : short(name);
}

export const pageSize = 20;
type Account = { creator_user_id: number; organization_id?: number; organization_name?: string; user_name?: string };
export type Activity = {
    activity_name: string; org_name: string; lms_origin?: string; context_id?: string; context_title?: string;
    created_at?: number; owner_name: string; creator_access?: Account[]; team_name?: string; is_owner: boolean; can_manage: boolean;
    identify_chat_originator: boolean; chat_visibility_enabled: boolean;
};
type Assistant = {
    id: number; name: string; chat_count: number; message_count: number; owner_name?: string; owner?: string;
};
export type Stats = {
    assistants: Assistant[]; total_students: number; total_chats: number; total_messages: number; active_last_7d: number;
};
type Participant = { name: string; first_access?: number; last_access?: number; access_count: number };
type AssignedPage = { alias: string; number: number; title: string; revision: number };
type Chat = { assigned_pages?: AssignedPage[]; chat_id: string; title: string; assistant_name: string; student_name?: string; message_count: number; updated_at: number };
type Message = { role: string; content: string; speaker?: string; interrupted?: boolean; attachment_count?: number; attachment_types?: string[] };
export type Transcript = { messages: Message[]; student_name?: string };
export type Students = { students: Participant[]; total: number };
export type Chats = { chats: Chat[]; total: number };

function object(value: unknown): value is Record<string, unknown> {
    return !!value && typeof value === 'object' && !Array.isArray(value);
}

function count(value: unknown): value is number {
    return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0;
}

function assignments(value: unknown) {
    return value === undefined || (Array.isArray(value) && value.length <= 100 && value.every(item =>
        object(item) && typeof item.alias === 'string' && typeof item.title === 'string' &&
        count(item.number) && item.number > 0 && count(item.revision) && item.revision > 0));
}

function list(value: unknown, key: string, id: string) {
    if (!object(value)) return false;
    const items = value[key];
    return count(value.total) && Array.isArray(items) && items.length <= pageSize &&
        items.length <= value.total && items.every(row => object(row) && typeof row[id] === 'string' &&
            (key !== 'chats' || assignments(row.assigned_pages)));
}

// Validate the fields that gate access or distinguish an empty page from a failed read.
const checks = {
    info: (data: unknown): data is Activity => object(data) && typeof data.is_owner === 'boolean' &&
        typeof data.identify_chat_originator === 'boolean' && typeof data.chat_visibility_enabled === 'boolean' &&
        (data.creator_access == null || Array.isArray(data.creator_access)),
    stats: (data: unknown): data is Stats => object(data) && Array.isArray(data.assistants) &&
        data.assistants.every(a => object(a) && count(a.id) && typeof a.name === 'string') &&
        [data.total_students, data.total_chats, data.total_messages, data.active_last_7d].every(count),
    students: (data: unknown): data is Students => list(data, 'students', 'name'),
    chats: (data: unknown): data is Chats => list(data, 'chats', 'chat_id'),
    transcript: (data: unknown): data is Transcript => object(data) && Array.isArray(data.messages) &&
        data.messages.every(m => object(m) && typeof m.role === 'string' && typeof m.content === 'string')
};

type Resource = keyof typeof checks;
type Payload<T extends Resource> = (typeof checks)[T] extends (v: unknown) => v is infer Data ? Data : never;

export async function read<T extends Resource>(kind: T, url: string, signal: AbortSignal): Promise<Payload<T>> {
    const response = await fetch(url, { signal, cache: 'no-store', referrerPolicy: 'no-referrer' });
    if (!response.ok) throw new Error('Dashboard request failed');
    const data: unknown = await response.json();
    if (!checks[kind](data)) throw new Error('Unexpected dashboard response');
    return data as Payload<T>;
}
