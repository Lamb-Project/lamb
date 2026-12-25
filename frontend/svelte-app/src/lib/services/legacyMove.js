/** Move an assistant, or a Knowledge Base, out of the old KB Server. LAMB 1.2 removes this (#665). */
import { apiAxios as axios } from '$lib/services/apiClient';
import { isAxiosError } from 'axios';
import { getApiUrl } from '$lib/config';
import { activeToken } from '$lib/session/team';

/**
 * @typedef {{ id: string, filename: string, status: string, problem: string | null, note?: string[] }} MovedFile
 * @typedef {{ kind?: 'kb' | 'file', id: string, name: string, problem?: string | null, owner_name?: string, new_kb_id?: string | null,
 *   files?: MovedFile[], to_copy?: number, waiting?: number, ready?: number, failed?: number }} MoveSource
 * @typedef {{ legacy: boolean, sources: MoveSource[], to_copy: number, can_switch: boolean, missing: boolean, can_go_back: boolean }} MoveState
 */

/**
 * @param {'get' | 'post'} method
 * @param {string} path
 * @param {{ data?: object, signal?: AbortSignal }} [options]
 */
async function call(method, path, options = {}) {
    try {
        const response = await axios.request({
            method, url: getApiUrl(path), headers: { Authorization: `Bearer ${activeToken()}` }, ...options
        });
        return response.data;
    } catch (error) {
        const detail = isAxiosError(error) ? error.response?.data?.detail : null;
        throw typeof detail === 'string' ? new Error(detail) : error;
    }
}

/** A Knowledge Base looks like an assistant with one source that cannot switch.
 * @param {MoveSource} source @returns {MoveState} */
const alone = (source) => ({ legacy: true, sources: [source], to_copy: source.to_copy ?? 0, can_switch: false, missing: false, can_go_back: false });

/** @param {'assistant' | 'kb'} kind @param {string | number} id @param {AbortSignal} signal @returns {Promise<MoveState>} */
export const getMove = async (kind, id, signal) => kind === 'kb'
    ? alone(await call('get', `/knowledgebases/kb/${id}/move`, { signal })) : call('get', `/assistant/${id}/move`, { signal });

/** Copies for a while. Call it again while `to_copy` is above zero.
 * @param {'assistant' | 'kb'} kind @param {string | number} id @param {AbortSignal} signal @returns {Promise<MoveState>} */
export const prepareMove = async (kind, id, signal) => kind === 'kb'
    ? alone(await call('post', `/knowledgebases/kb/${id}/move`, { data: {}, signal }))
    : call('post', `/assistant/${id}/move/prepare`, { data: {}, signal });

/** @param {string | number} id @param {boolean} acceptMissing @returns {Promise<MoveState>} */
export const switchAssistant = (id, acceptMissing) => call('post', `/assistant/${id}/move/switch`, { data: { accept_missing: acceptMissing } });

/** @param {string | number} id @returns {Promise<MoveState>} */
export const switchBack = (id) => call('post', `/assistant/${id}/move/back`, { data: {} });
