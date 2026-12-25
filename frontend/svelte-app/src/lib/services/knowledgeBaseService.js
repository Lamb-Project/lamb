/** The lists of Knowledge Bases, and what an owner does with a whole one. */
import { browser } from '$app/environment';
import { apiAxios as axios } from '$lib/services/apiClient';
import { getApiUrl } from '$lib/config';
import { activeToken } from '$lib/session/team';
import { isAxiosError } from 'axios';

/**
 * @typedef {Object} KnowledgeBase
 * @property {string} id
 * @property {string} name
 * @property {string} [description]
 * @property {number} [created_at]
 * @property {boolean} [is_owner]
 * @property {boolean} [is_shared]
 * @property {string | null} [shared_by]
 * @property {boolean} [legacy] - On the old KB Server
 */

/** @template T @param {(headers: { headers: Record<string, string> }) => Promise<{ data: T }>} send */
async function answer(send) {
    if (!browser) throw new Error('Knowledge bases are only available in the browser.');
    const token = activeToken();
    if (!token) throw new Error('User not authenticated.');
    try {
        return (await send({ headers: { Authorization: `Bearer ${token}` } })).data;
    } catch (error) {
        const detail = isAxiosError(error) ? error.response?.data?.detail : null;
        throw typeof detail === 'string' ? new Error(detail) : error;
    }
}

/** @param {'user' | 'shared'} which @returns {Promise<KnowledgeBase[] & { oldServerDown?: boolean }>} */
async function list(which) {
    const found = await answer((options) => axios.get(getApiUrl(`/knowledgebases/${which}`), options));
    if (!Array.isArray(found?.knowledge_bases)) throw new Error('The list of knowledge bases could not be read.');
    return Object.assign(found.knowledge_bases, { oldServerDown: found.kb_server_available === false });
}

/** Those of the current user. */
export const getUserKnowledgeBases = () => list('user');

/** Those that colleagues share with the organization. */
export const getSharedKnowledgeBases = () => list('shared');

/** Both, without the list that fails. @returns {Promise<KnowledgeBase[]>} */
export async function getKnowledgeBases() {
    const found = await Promise.all([getUserKnowledgeBases().catch(() => []), getSharedKnowledgeBases().catch(() => [])]);
    return found.flat();
}

/** @param {{ name: string, description?: string }} data @returns {Promise<{ kb_id: string, name: string }>} */
export const createKnowledgeBase = (data) => answer((options) => axios.post(getApiUrl('/knowledgebases'), data, options));

/** @param {string} id */
export const deleteKnowledgeBase = (id) => answer((options) => axios.delete(getApiUrl(`/knowledgebases/kb/${id}`), options));

/** @param {string} id @param {boolean} shared */
export const toggleKBSharing = (id, shared) =>
    answer((options) => axios.put(getApiUrl(`/knowledgebases/kb/${id}/share`), { is_shared: shared }, options));
