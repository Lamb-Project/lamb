import { activeToken, activeEmail } from '$lib/session/team';
import { getApiUrl } from '$lib/config';
import { browser } from '$app/environment';
// Shared axios instance with global 401 handling (#352, M1/M2/M3).
import { apiAxios as axios, apiJson } from '$lib/services/apiClient';
import { isAxiosError } from 'axios';
import { normalizeAssistantData } from '$lib/utils/assistantData';

/** Validate an imported filter definition without sampling or starting a conversation.
 * @param {string} systemPrompt
 * @param {Record<string, any>} metadata
 */
export async function validatePromptFilters(systemPrompt, metadata) {
	const response = await axios.post(getApiUrl('/assistant/prompt-filters/preview'), {
		system_prompt: systemPrompt, metadata, validate_only: true
	}, { headers: { Authorization: `Bearer ${activeToken()}` } });
	return response.data;
}

/**
 * Whether a Library document can be sent whole to an assistant. `problem` is one word if it cannot.
 * @param {string} itemId
 * @param {number | null} [assistantId] The assistant that already has it, checked with the access of its owner.
 * @returns {Promise<{ item_id: string, title: string | null, library_id: string | null, library: string | null,
 *   characters: number, limit: number, problem: string | null }>}
 */
export function getFixedDocument(itemId, assistantId = null) {
	const query = new URLSearchParams({ item_id: itemId, ...(assistantId ? { assistant_id: String(assistantId) } : {}) });
	return apiJson(`/assistant/fixed-document?${query}`);
}

/**
 * @typedef {Object} Assistant - Defines the structure of an assistant object from the API
 * @property {number} id
 * @property {string} name
 * @property {string} [description]
 */

/**
 * @typedef {Object} ApiAssistant - Defines the structure returned by getAssistantById API
 * @property {number} id
 * @property {string} name
 * @property {string} [description]
 * @property {string} [owner]
 * @property {boolean} [is_owner]
 * @property {boolean} [can_delete_team_draft]
 * @property {boolean} [enabled]
 * @property {boolean} [published] - Note: API uses 'published', frontend store uses 'is_published'
 * @property {string} [system_prompt]
 * @property {string} [prompt_template]
 * @property {string} [api_callback] - Deprecated, use metadata instead
 * @property {string} [metadata] - JSON string containing plugin configuration
 * @property {number} [RAG_Top_k]
 * @property {string} [RAG_collections]
 * @property {string} [group_id]
 * @property {string} [group_name]
 * @property {string} [oauth_consumer_name]
 * @property {number} [published_at]
 */

// Creator must distinguish a broken response from a teacher with no assistants.
export class InvalidAssistantListError extends Error {}

/**
 * Get assistants list for the logged-in user.
 * @param {number} [limit=10] - Number of assistants per page.
 * @param {number} [offset=0] - Offset for pagination.
 * @param {{search?: string, status?: string, sortBy?: string, sortOrder?: string, signal?: AbortSignal}} [options]
 * @returns {Promise<{assistants: import('../stores/assistantStore').Assistant[], total_count: number}>} Object with assistants list and total count.
 * @throws {Error} If not authenticated or fetch fails
 */
export async function getAssistants(limit = 10, offset = 0, options = {}) {
	if (!browser) {
		console.warn('getAssistants called outside browser context');
		return { assistants: [], total_count: 0 }; // Return empty paginated structure
	}
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}

	const urlParams = new URLSearchParams({
		limit: limit.toString(),
		offset: offset.toString()
	});
	for (const [field, value] of Object.entries({
		search: options.search?.trim(), status: options.status,
		sort_by: options.sortBy, sort_order: options.sortOrder
	})) {
		if (value) urlParams.set(field, value);
	}
	const apiUrl = getApiUrl(`/assistant/get_assistants?${urlParams}`);

	const response = await fetch(apiUrl, {
		signal: options.signal,
		headers: {
			Authorization: `Bearer ${token}`,
			'Content-Type': 'application/json'
		}
	});

	if (!response.ok) {
		let errorDetail = 'Failed to fetch assistants';
		try {
			const error = await response.json();
			errorDetail = error?.detail || errorDetail;
		} catch (e) {
			// Ignore if response is not JSON
		}
		console.error('API error response status:', response.status, 'Detail:', errorDetail);
		throw new Error(errorDetail);
	}

	const data = await response.json();

	// Validate the owned list contract before the store replaces its last good page.
	// An empty page beyond the last result is valid after a deletion.
	if (!Array.isArray(data?.assistants) || !Number.isSafeInteger(data.total_count)
		|| data.total_count < data.assistants.length
		|| (data.assistants.length === 0 && offset < data.total_count)
		|| data.assistants.some((/** @type {any} */ row) =>
			!Number.isSafeInteger(row?.id) || typeof row.name !== 'string')) {
		throw new InvalidAssistantListError('Invalid assistant list');
	}
	return {
		assistants: data.assistants.map(normalizeAssistantData),
		total_count: data.total_count
	};
}

/**
 * Get details for a specific assistant by ID.
 * @param {number} assistantId - The ID of the assistant to fetch.
 * @returns {Promise<ApiAssistant>} The assistant details.
 * @throws {Error} If not authenticated or fetch fails.
 */
export async function getAssistantById(assistantId) {
	if (!browser) {
		throw new Error('getAssistantById called outside browser context');
	}
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}

	const apiUrl = getApiUrl(`/assistant/get_assistant/${assistantId}`);

	const response = await fetch(apiUrl, {
		headers: {
			Authorization: `Bearer ${token}`,
			'Content-Type': 'application/json',
			'Cache-Control': 'no-cache, no-store, must-revalidate',
			Pragma: 'no-cache'
		},
		cache: 'no-store' // Prevent browser caching of GET request
	});

	if (!response.ok) {
		let errorDetail = `Failed to fetch assistant with ID ${assistantId}`;
		try {
			const error = await response.json();
			errorDetail = error?.detail || errorDetail;
		} catch (e) {
			/* Ignore */
		}
		console.error('API error response status:', response.status, 'Detail:', errorDetail);
		throw new Error(errorDetail);
	}

	return normalizeAssistantData(await response.json());
}

/**
 * Publish assistant by updating its status
 * @param {string} assistantId
 * @param {string} assistantName
 * @param {string} groupName
 * @param {string} oauthConsumerName
 * @returns {Promise<any>}
 */
export async function publishAssistant(assistantId, assistantName, groupName, oauthConsumerName) {
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}

	const apiUrl = getApiUrl(`/assistant/update_assistant/${assistantId}`);

	const bodyData = {
		name: assistantName,
		group_name: groupName,
		oauth_consumer_name: oauthConsumerName,
		is_published: true
	};

	const response = await fetch(apiUrl, {
		method: 'PUT',
		headers: {
			Authorization: `Bearer ${token}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify(bodyData)
	});

	if (!response.ok) {
		let errorDetail = 'Failed to publish assistant (update failed)';
		try {
			const error = await response.json();
			errorDetail = error?.detail || errorDetail;
		} catch (e) {
			/* Ignore JSON parse error */
		}
		console.error('Publish (update) error:', response.status, errorDetail);
		throw new Error(errorDetail);
	}

	return await response.json();
}

/**
 * Unpublish assistant
 * @param {string} assistantId
 * @param {string} groupId
 * @param {string} userEmail
 * @returns {Promise<any>}
 */
export async function unpublishAssistant(assistantId, groupId, userEmail) {
	// Use the correct publish status endpoint and method
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}
	const apiUrl = getApiUrl(`/assistant/publish/${assistantId}`);
	const response = await fetch(apiUrl, {
		method: 'PUT',
		headers: {
			Authorization: `Bearer ${token}`,
			'Content-Type': 'application/json'
		},
		body: JSON.stringify({ publish_status: false })
	});
	if (!response.ok) {
		let errorDetail = 'Failed to unpublish assistant';
		try {
			const error = await response.json();
			errorDetail = error?.detail || errorDetail;
		} catch (e) {
			/* Ignore */
		}
		console.error('Unpublish error:', response.status, errorDetail);
		throw new Error(errorDetail);
	}
	return await response.json();
}

/**
 * Delete an assistant
 * @param {string} id - The ID of the assistant to delete
 * @returns {Promise<Object>} Response data
 */
export async function deleteAssistant(id) {
	try {
		const token = activeToken();
		if (!token) {
			throw new Error('Not authenticated');
		}
		const userEmail = activeEmail();
		if (!userEmail) {
			throw new Error('User email not found in localStorage');
		}

		// Correct endpoint based on likely pattern, confirm if needed
		const apiUrl = getApiUrl(
			`/assistant/delete_assistant/${id}?owner=${encodeURIComponent(userEmail)}`
		);

		const response = await fetch(apiUrl, {
			method: 'DELETE',
			headers: {
				Authorization: `Bearer ${token}`
			}
		});

		if (!response.ok) {
			let errorData = { detail: `Error: ${response.status}` };
			try {
				errorData = await response.json();
			} catch (e) {
				/* Ignore parse error */
			}

			if (response.status === 403) {
				throw new Error('You do not have permission to delete this assistant');
			} else if (response.status === 404) {
				throw new Error('Assistant not found');
			} else {
				throw new Error(errorData.detail || `Error: ${response.status}`);
			}
		}

		// Check if response has content before parsing JSON
		const text = await response.text();
		return text ? JSON.parse(text) : {};
	} catch (error) {
		console.error('Error deleting assistant:', error);
		// Rethrow the original error or a new one with more context
		if (error instanceof Error) {
			throw error;
		} else {
			throw new Error('An unknown error occurred during assistant deletion');
		}
	}
}

/**
 * @typedef {Object} SystemCapabilities
 * @property {string[]} [prompt_processors] - List of available prompt processors.
 * @property {Object.<string, any>} [connectors] - Dictionary of available connectors/models.
 * @property {string[]} [rag_processors] - List of available RAG processors.
 */

/**
 * Get system capabilities (connectors, models, etc.)
 * @returns {Promise<SystemCapabilities>} System capabilities
 */
export async function getSystemCapabilities() {
	const token = activeToken(); // Simplified auth check for now
	if (!token) {
		throw new Error('Not authenticated');
	}
	// Assuming capabilities endpoint is relative to base URL
	const response = await fetch(getApiUrl(`/system/capabilities`), {
		headers: {
			Authorization: `Bearer ${token}`
		}
	});
	if (!response.ok) {
		let errorDetail = 'Failed to fetch system capabilities';
		try {
			const error = await response.json();
			errorDetail = error?.detail || errorDetail;
		} catch (e) {
			/* Ignore */
		}
		throw new Error(errorDetail);
	}
	return await response.json();
}

// A lost acknowledgment can still mean the server wrote the record. Never
// replay such a write automatically or dismiss the teacher's editor.
const SAVE_TIMEOUT_MS = 30_000;
export class UnconfirmedAssistantSave extends Error {}

/** @param {unknown} data @param {number} [expectedId] */
function confirmedSave(data, expectedId) {
	if (!data || typeof data !== 'object' || !('assistant_id' in data) ||
		typeof data.assistant_id !== 'number' || !Number.isSafeInteger(data.assistant_id) ||
		data.assistant_id < 1 || (expectedId !== undefined && data.assistant_id !== expectedId)) {
		throw new UnconfirmedAssistantSave();
	}
	return { ...data, assistant_id: data.assistant_id };
}

/**
 * Creates a new assistant.
 * @param {object} assistantData - The data for the new assistant.
 * @returns {Promise<{assistant_id: number}>} The confirmed ID of the new assistant.
 * @throws {Error} If the request fails, including specific name conflict errors.
 */
export async function createAssistant(assistantData) {
	if (!browser) {
		throw new Error('Cannot create assistant in server environment');
	}
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}

	const url = getApiUrl('/assistant/create_assistant');

	try {
		const response = await axios.post(url, assistantData, {
			timeout: SAVE_TIMEOUT_MS,
			headers: {
				Authorization: `Bearer ${token}`,
				'Content-Type': 'application/json'
			}
		});

		return confirmedSave(response.data);
	} catch (error) {
		if (error instanceof UnconfirmedAssistantSave) throw error;
		if (isAxiosError(error) && !error.response) throw new UnconfirmedAssistantSave();
		let errorMessage = 'Failed to create assistant.';

		if (isAxiosError(error) && error.response) {
			const errorData = error.response.data;

			// Check for specific name conflict error detail
			if (typeof errorData?.detail === 'string' && errorData.detail.includes('already exists for this owner')) {
				const match = errorData.detail.match(/named '([^']+)' already exists/);
				const existingName = match ? match[1] : 'this name';
				errorMessage = `An assistant named '${existingName}' already exists. Please choose a different name.`;
			} else {
				// Use detail or message if available, otherwise status text
				errorMessage =
					errorData?.detail ||
					errorData?.message ||
					`Request failed with status ${error.response.status}`;
			}
		} else if (error instanceof Error) {
			// Handle non-Axios errors (e.g., network errors)
			errorMessage = error.message;
		}

		// Throw an error that the form can catch and display
		throw new Error(errorMessage);
	}
}

/**
 * Download assistant data
 * @param {string} assistantId
 * @returns {Promise<void>}
 * @throws {Error}
 */
export async function downloadAssistant(assistantId) {
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}
	// TODO: Confirm this endpoint exists and works as expected
	const apiUrl = getApiUrl(`/assistant/download_assistant/${assistantId}`);

	try {
		const response = await fetch(apiUrl, {
			headers: {
				Authorization: `Bearer ${token}`
			}
		});

		if (!response.ok) {
			let errorDetail = 'Failed to download assistant';
			try {
				const error = await response.json(); // Try to get JSON error detail
				errorDetail = error?.detail || `HTTP error! status: ${response.status}`;
			} catch (e) {
				errorDetail = `HTTP error! status: ${response.status}`; // Fallback if no JSON body
			}
			throw new Error(errorDetail);
		}

		const blob = await response.blob();
		const contentDisposition = response.headers.get('content-disposition');
		let filename = `assistant_${assistantId}.json`; // Default filename
		if (contentDisposition) {
			const filenameMatch = contentDisposition.match(/filename="?(.+?)"?$/i);
			if (filenameMatch && filenameMatch[1]) {
				filename = filenameMatch[1];
			}
		}

		// Create a link and trigger download
		const link = document.createElement('a');
		link.href = URL.createObjectURL(blob);
		link.setAttribute('download', filename);
		document.body.appendChild(link);
		link.click();
		document.body.removeChild(link);
		URL.revokeObjectURL(link.href); // Clean up
	} catch (error) {
		console.error('Download error:', error);
		if (error instanceof Error) {
			throw error; // Re-throw specific error
		} else {
			throw new Error('An unknown error occurred during download.');
		}
	}
}

/**
 * Update an existing assistant.
 * @param {number} assistantId - The ID of the assistant to update.
 * @param {Partial<ApiAssistant>} assistantData - The data to update.
 * @returns {Promise<{assistant_id: number}>} The confirmed ID of the updated assistant.
 * @throws {Error} If not authenticated or update fails.
 */
export async function updateAssistant(assistantId, assistantData) {
	if (!browser) {
		throw new Error('Cannot update assistant in server environment');
	}
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}

	// Ensure assistantData only contains allowed fields for update
	const allowedFields = [
		'enabled',
		'name',
		'description',
		'system_prompt',
		'prompt_template',
		'RAG_Top_k',
		'RAG_collections',
		'metadata'
	];
	// A cleared description is a deliberate edit. Omit other unset fields.
	const filteredData = Object.fromEntries(
		Object.entries(assistantData)
			.filter(([key, value]) => allowedFields.includes(key) && (value != null || key === 'description'))
			.map(([key, value]) => [key, value ?? ''])
	);

	const url = getApiUrl(`/assistant/update_assistant/${assistantId}`);

	const controller = new AbortController();
	const timer = setTimeout(() => controller.abort(), SAVE_TIMEOUT_MS);
	try {
		const response = await fetch(url, {
			method: 'PUT',
			signal: controller.signal,
			headers: {
				Authorization: `Bearer ${token}`,
				'Content-Type': 'application/json'
			},
			body: JSON.stringify(filteredData)
		}).catch(() => { throw new UnconfirmedAssistantSave(); });

		if (!response.ok) {
			const error = await response.json().catch(() => null);
			throw new Error(error?.detail || `Failed to update assistant with ID ${assistantId}`);
		}

		const result = await response.json().catch(() => null);
		return confirmedSave(result, Number(assistantId));
	} finally {
		clearTimeout(timer);
	}
}

/**
 * Sets the publish status of an assistant.
 * @param {number} assistantId - The ID of the assistant.
 * @param {boolean} publishStatus - The desired publish status (true for publish, false for unpublish).
 * @returns {Promise<ApiAssistant>} The full updated assistant details.
 * @throws {Error} If not authenticated, API call fails, or required config is missing.
 */
export async function setAssistantPublishStatus(assistantId, publishStatus) {
	if (!browser) {
		throw new Error('Cannot change publish status in server environment');
	}
	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}

	const apiUrl = getApiUrl(`/assistant/publish/${assistantId}`);

	try {
		const response = await fetch(apiUrl, {
			method: 'PUT',
			headers: {
				Authorization: `Bearer ${token}`,
				'Content-Type': 'application/json'
			},
			body: JSON.stringify({ publish_status: publishStatus })
		});

		if (!response.ok) {
			let errorDetail = `Failed to set publish status for assistant ${assistantId}`;
			try {
				const error = await response.json();
				errorDetail = error?.detail || errorDetail;
			} catch (e) {
				/* Ignore if response is not JSON */
			}
			throw new Error(errorDetail);
		}

		return normalizeAssistantData(await response.json());
	} catch (error) {
		let errorMessage = 'Failed to set publish status.';

		if (error instanceof Error) {
			errorMessage = error.message;
		}

		throw new Error(errorMessage);
	}
}

/**
 * Get assistants shared with the current user
 * @returns {Promise<{assistants: Assistant[], count: number}>} Object with shared assistants list and count
 * @throws {Error} If not authenticated or fetch fails
 */
export async function getSharedAssistants() {
	if (!browser) {
		console.warn('getSharedAssistants called outside browser context');
		return { assistants: [], count: 0 };
	}

	const token = activeToken();
	if (!token) {
		throw new Error('Not authenticated');
	}

	try {
		const apiUrl = getApiUrl('/lamb/assistant-sharing/shared-with-me');

		const response = await fetch(apiUrl, {
			headers: {
				Authorization: `Bearer ${token}`
			}
		});

		if (!response.ok) {
			const errorData = await response.json().catch(() => ({ detail: 'Unknown error' }));
			throw new Error(errorData.detail || 'Failed to fetch shared assistants');
		}

		const data = await response.json();

		return {
			assistants: Array.isArray(data.assistants)
				? data.assistants.map(normalizeAssistantData)
				: [],
			count: data.count || 0
		};
	} catch (error) {
		throw error;
	}
}

/** @param {number | string} assistantId @param {boolean} enabled */
export async function setAssistantEnabled(assistantId, enabled) {
	// The detail page uses route IDs (strings). List rows and the API use numbers.
	const id = Number(assistantId);
	if (!Number.isSafeInteger(id) || id < 1) throw new Error('Invalid assistant ID');
	const result = await apiJson(`/assistant/${id}/enabled`, {
		method: 'PATCH', body: JSON.stringify({ enabled })
	});
	if (result?.assistant_id !== id || result.enabled !== enabled) {
		throw new Error('Assistant availability was not confirmed');
	}
}
