import { activeToken } from '$lib/session/team';
/**
 * Template Service
 * 
 * Handles API communication for prompt templates management.
 * All methods require authentication via JWT token.
 */

// Shared axios instance with global 401 handling (#352, M1/M2/M3).
import { apiAxios as axios } from '$lib/services/apiClient';
import { getApiUrl } from '../config';

const TEMPLATES_BASE = getApiUrl('/prompt-templates');

/**
 * Get authorization headers with JWT token
 */
function getAuthHeaders() {
    const token = activeToken();
    if (!token) {
        throw new Error('No authentication token found');
    }
    return {
        'Authorization': `Bearer ${token}`,
        'Content-Type': 'application/json'
    };
}

/**
 * Create a new template
 * @param {Object} templateData - Template data
 * @param {string} templateData.name - Template name (required)
 * @param {string} templateData.description - Description (optional)
 * @param {string} templateData.system_prompt - System prompt (optional)
 * @param {string} templateData.prompt_template - Prompt template (optional)
 * @param {boolean} templateData.is_shared - Share with organization (default: false)
 * @returns {Promise<import('$lib/stores/templatePager.svelte').PromptTemplate>} Created template
 */
export async function createTemplate(templateData) {
    try {
        const response = await axios.post(`${TEMPLATES_BASE}/create`, templateData, {
            headers: getAuthHeaders()
        });
        return response.data;
    } catch (error) {
        console.error('Error creating template:', error);
        throw error;
    }
}

/**
 * Update an existing template
 * @param {number} templateId - Template ID
 * @param {Object} updates - Fields to update
 * @returns {Promise<import('$lib/stores/templatePager.svelte').PromptTemplate>} Updated template
 */
export async function updateTemplate(templateId, updates) {
    try {
        const response = await axios.put(`${TEMPLATES_BASE}/${templateId}`, updates, {
            headers: getAuthHeaders()
        });
        return response.data;
    } catch (error) {
        console.error('Error updating template:', error);
        throw error;
    }
}

/**
 * Delete a template
 * @param {number} templateId - Template ID
 * @returns {Promise<void>}
 */
export async function deleteTemplate(templateId) {
    try {
        await axios.delete(`${TEMPLATES_BASE}/${templateId}`, {
            headers: getAuthHeaders()
        });
    } catch (error) {
        console.error('Error deleting template:', error);
        throw error;
    }
}

/**
 * Duplicate a template
 * @param {number} templateId - Template ID to duplicate
 * @param {string} newName - Optional new name (will use "Copy of..." if not provided)
 * @returns {Promise<import('$lib/stores/templatePager.svelte').PromptTemplate>} New template
 */
export async function duplicateTemplate(templateId, newName = null) {
    try {
        const response = await axios.post(
            `${TEMPLATES_BASE}/${templateId}/duplicate`,
            { new_name: newName },
            { headers: getAuthHeaders() }
        );
        return response.data;
    } catch (error) {
        console.error('Error duplicating template:', error);
        throw error;
    }
}

/**
 * Toggle sharing status of a template
 * @param {number} templateId - Template ID
 * @param {boolean} isShared - New sharing status
 * @returns {Promise<import('$lib/stores/templatePager.svelte').PromptTemplate>} Updated template
 */
export async function toggleTemplateSharing(templateId, isShared) {
    try {
        const response = await axios.put(
            `${TEMPLATES_BASE}/${templateId}/share`,
            { is_shared: isShared },
            { headers: getAuthHeaders() }
        );
        return response.data;
    } catch (error) {
        console.error('Error toggling template sharing:', error);
        throw error;
    }
}

/**
 * Export templates as JSON
 * @param {Array<number>} templateIds - Array of template IDs to export
 * @returns {Promise<Object>} Export data with templates array
 */
export async function exportTemplates(templateIds) {
    try {
        const response = await axios.post(
            `${TEMPLATES_BASE}/export`,
            { template_ids: templateIds },
            { headers: getAuthHeaders() }
        );
        return response.data;
    } catch (error) {
        console.error('Error exporting templates:', error);
        throw error;
    }
}

/**
 * Download exported templates as JSON file
 * @param {Array<number>} templateIds - Array of template IDs to export
 * @param {string} filename - Optional filename (default: prompt-templates-export.json)
 */
export async function downloadTemplatesExport(templateIds, filename = 'prompt-templates-export.json') {
    try {
        const exportData = await exportTemplates(templateIds);
        
        // Create blob and download
        const blob = new Blob([JSON.stringify(exportData, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);
        URL.revokeObjectURL(url);
    } catch (error) {
        console.error('Error downloading templates export:', error);
        throw error;
    }
}

