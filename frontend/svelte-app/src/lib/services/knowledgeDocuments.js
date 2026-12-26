/** The Knowledge Bases inside LAMB: their documents, passages and rebuilds. */
import { apiAxios as axios } from '$lib/services/apiClient';
import { isAxiosError } from 'axios';
import { getApiUrl } from '$lib/config';
import { activeToken } from '$lib/session/team';

/**
 * @typedef {{ item_id: string, library_id: string, title: string, status: string, problem: string | null, passage_count: number,
 *   update?: 'running' | 'failed' | null }} KnowledgeDocument
 * @typedef {{ settings: { passage_bytes: number, embedding: { provider: string, model: string } }, documents: KnowledgeDocument[] }} KnowledgeBuild
 * @typedef {{ id: string, name: string, description: string, is_owner: boolean, can_modify: boolean, is_shared: boolean,
 *   shared_by: string | null, rebuild: KnowledgeBuild | null } & KnowledgeBuild} KnowledgeBase
 * @typedef {{ position: number, text: string, headings: string[], first_page: number | null, last_page: number | null }} Passage
 * @typedef {{ similarity: number, data: string, metadata: { title?: string, filename?: string, first_page?: number | null, last_page?: number | null } }} Found
 * @typedef {{ id: string, filename: string, citation: string, file_url: string }} OldFile
 * @typedef {{ id: string, name: string, description: string, is_owner: boolean, shared_by: string | null, files: OldFile[] }} OldKnowledgeBase
 */

/** Those of the old KB Server have a number.
 * @param {string} id */
export const isLegacy = (id) => /^\d+$/.test(id);

/**
 * @param {'get' | 'post' | 'patch' | 'delete'} method
 * @param {string} path
 * @param {{ data?: object, params?: object, signal?: AbortSignal }} [options]
 */
async function call(method, path, options = {}) {
    try {
        const response = await axios.request({
            method, url: getApiUrl(`/knowledgebases/kb/${path}`),
            headers: { Authorization: `Bearer ${activeToken()}` }, ...options
        });
        return response.data;
    } catch (error) {
        const detail = isAxiosError(error) ? error.response?.data?.detail : null;
        throw typeof detail === 'string' ? new Error(detail) : error;
    }
}

/** @param {string} id @param {AbortSignal} [signal] @returns {Promise<KnowledgeBase>} */
export const getKnowledgeBase = (id, signal) => call('get', id, { signal });

/** @param {string} id @param {AbortSignal} [signal] @returns {Promise<OldKnowledgeBase>} */
export const getOldKnowledgeBase = (id, signal) => call('get', id, { signal });

/** @param {string} id @param {string} file */
export const deleteOldFile = (id, file) => call('delete', `${id}/files/${file}`);

/** @param {string} id @param {{ name?: string, description?: string }} data */
export const describe = (id, data) => call('patch', id, { data });

/** @param {string} id @param {string} library @param {string[]} items */
export const addDocuments = (id, library, items) =>
    call('post', `${id}/documents`, { data: { library_id: library, item_ids: items } });

/** @param {string} id @param {string} item */
export const removeDocument = (id, item) => call('delete', `${id}/documents/${item}`);

/** @param {string} id @param {string} item @param {number} offset @param {AbortSignal} [signal]
 *  @returns {Promise<{ total: number, passages: Passage[] }>} */
export const getPassages = (id, item, offset, signal) =>
    call('get', `${id}/documents/${item}/passages`, { params: { offset, limit: 20 }, signal });

/** @param {string} id */
export const rebuild = (id) => call('post', `${id}/rebuild`, { data: {} });

/** @param {string} id */
export const cancelRebuild = (id) => call('delete', `${id}/rebuild`);

/** @param {string} id @param {string} question @returns {Promise<Found[]>} */
export const ask = async (id, question) =>
    (await call('post', `${id}/query`, { data: { query_text: question, plugin_params: { top_k: 5 } } })).results;
