// assistantFormFetchers.js
/**
 * Pure fetch functions for AssistantForm data dependencies.
 * Extracted from AssistantForm.svelte to enable isolated testing.
 */

import { getUserKnowledgeBases, getSharedKnowledgeBases } from '$lib/services/knowledgeBaseService';
import { fetchAccessibleRubrics } from '$lib/services/rubricService';
import { apiJson } from '$lib/services/apiClient';
import { isKbBasedRag, isRubricRag } from '$lib/utils/ragProcessorHelpers.js';
import { getAssistantMetadataObject } from '$lib/utils/assistantData';

/** @typedef {ReturnType<typeof import('./assistantFormState.svelte.js').createAssistantFormState>} AssistantForm */

/**
 * Fetches accessible knowledge bases (owned + shared).
 * @param {Pick<AssistantForm, 'selectedRagProcessor' | 'loadingKnowledgeBases' | 'kbFetchAttempted' | 'knowledgeBaseError' | 'ownedKnowledgeBases' | 'sharedKnowledgeBases'>} form
 * @param {AbortSignal} [signal] Lifetime of the editor that requested these lists.
 */
export async function fetchKnowledgeBases(form, signal) {
	if (signal?.aborted || form.loadingKnowledgeBases || form.kbFetchAttempted) return;
	if (!isKbBasedRag(form.selectedRagProcessor)) return;

	form.loadingKnowledgeBases = true;
	form.knowledgeBaseError = '';

	try {
		const [owned, shared] = await Promise.all([
			getUserKnowledgeBases(),
			getSharedKnowledgeBases()
		]);
		if (signal?.aborted) return;
		owned.sort((a, b) => a.name.localeCompare(b.name));
		shared.sort((a, b) => a.name.localeCompare(b.name));
		form.ownedKnowledgeBases = owned;
		form.sharedKnowledgeBases = shared;
	} catch (err) {
		if (signal?.aborted || (err instanceof Error && err.message.startsWith('Session expired'))) return;
		console.error('Error fetching knowledge bases:', err);
		form.knowledgeBaseError = err instanceof Error ? err.message : 'Failed to load knowledge bases';
		form.ownedKnowledgeBases = [];
		form.sharedKnowledgeBases = [];
	} finally {
		if (!signal?.aborted) {
			form.loadingKnowledgeBases = false;
			form.kbFetchAttempted = true;
		}
	}
}

/**
 * Fetch ready-to-use rubric choices. Ignore a late response to an earlier filter.
 * @param {Pick<AssistantForm, 'selectedRagProcessor' | 'loadingRubrics' | 'rubricsFetchAttempted' | 'rubricError' | 'accessibleRubrics'>} form
 * @param {Parameters<typeof fetchAccessibleRubrics>[0]} [page]
 */
export async function fetchRubricsList(form, page = undefined) {
	if (!page && (form.loadingRubrics || form.rubricsFetchAttempted)) return;
	if (!isRubricRag(form.selectedRagProcessor)) return;

	form.loadingRubrics = true;
	form.rubricError = '';

	try {
		const response = await fetchAccessibleRubrics(page);
		if (page?.signal?.aborted) return;
		if (page && (!Array.isArray(response.data) || !response.pagination)) {
			throw new Error('Rubric paging requires the matching Creator API.');
		}
		form.accessibleRubrics = page ? response.data : response.rubrics || [];
		return response;
	} catch (err) {
		if (page?.signal?.aborted) return;
		form.rubricError = err instanceof Error ? err.message : 'Failed to load rubrics';
		form.accessibleRubrics = [];
	} finally {
		if (!page?.signal?.aborted) {
			form.loadingRubrics = false;
			form.rubricsFetchAttempted = true;
		}
	}
}

/**
 * Fetches the user's files.
 * @param {Pick<AssistantForm, 'loadingFiles' | 'filesFetchAttempted' | 'fileError' | 'userFiles' | 'selectedFilePath'>} form
 * @param {{ force?: boolean, assistant?: any, signal?: AbortSignal }} options
 */
export async function fetchUserFiles(form, { force = false, assistant = null, signal } = {}) {
	if (signal?.aborted || form.loadingFiles || (!force && form.filesFetchAttempted)) return;
	form.loadingFiles = true;
	form.fileError = '';

	try {
		const data = await apiJson('/files/list', { signal });
		if (signal?.aborted) return;
		form.userFiles = data;
		const callbackData = getAssistantMetadataObject(assistant);
		// A refresh after upload must not undo changes made in the open draft.
		if (!force && callbackData.file_path && form.userFiles.some(file => file.path === callbackData.file_path)) {
			form.selectedFilePath = callbackData.file_path;
		}
	} catch (err) {
		if (signal?.aborted || (err instanceof Error && err.message.startsWith('Session expired'))) return;
		form.fileError = err instanceof Error ? err.message : 'Failed to load files';
		form.userFiles = [];
	} finally {
		if (!signal?.aborted) {
			form.loadingFiles = false;
			form.filesFetchAttempted = true;
		}
	}
}
