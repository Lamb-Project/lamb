import { apiJson } from './apiClient';

/**
 * @typedef {{published_assistants_count:number,max_published_assistants:number|null,quota_source:'user'|'organization'|'system'|'exempt',can_publish:boolean}} Usage
 * @typedef {Usage & {id:number,name:string,email:string,user_override:number|null}} Creator
 * @typedef {{users:Creator[],system_default:number,organization_default:number|null,max_published_assistants:number,total:number,offset:number,limit:number}} Organization
 */

/** @returns {Promise<Usage>} */
export async function publicationUsage() {
    const { data } = await apiJson('/me', { cache:'no-store' });
    return data;
}

/** @param {string} slug */
const organization = slug => '/admin/organizations/' + encodeURIComponent(slug) + '/quotas';

/** @param {string} slug @param {number} offset @param {string} search @returns {Promise<Organization>} */
export async function getQuotas(slug, offset, search) {
    const query = new URLSearchParams({ offset:String(offset), limit:'25', search });
    return apiJson(organization(slug) + '?' + query, { cache:'no-store' });
}

/** @param {string} slug @param {number|null} id @param {number|null} value */
export async function setQuota(slug, id, value) {
    const url = id === null ? organization(slug) : '/admin/users/' + id + '/quota';
    return apiJson(url, { method:'PUT', body:JSON.stringify({max_published_assistants:value}) });
}
