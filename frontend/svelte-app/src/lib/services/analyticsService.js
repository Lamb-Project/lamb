import { activeToken } from '$lib/session/team';
/**
 * Analytics Service
 * Provides API calls for assistant chat analytics
 * 
 * Created: December 27, 2025
 */

import { getApiUrl } from '$lib/config';
import { browser } from '$app/environment';
// Shared axios instance with global 401 handling (#352, M1/M2/M3).
import { apiAxios as axios } from '$lib/services/apiClient';

/**
 * @typedef {Object} ChatSummary
 * @property {string} id - Chat ID
 * @property {string} title - Chat title
 * @property {string} source - activity, lamb_internal or api
 * @property {string|null} [user_id] - Anonymous in Creator
 * @property {null} [user_name] - Withheld
 * @property {null} [user_email] - Withheld
 * @property {number} message_count - Number of messages in chat
 * @property {string} created_at - Chat creation timestamp
 * @property {string} updated_at - Last update timestamp
 */

/**
 * @typedef {Object} ChatListResponse
 * @property {ChatSummary[]} chats - List of chats
 * @property {number} total - Total number of chats
 * @property {number} page - Current page
 * @property {number} per_page - Items per page
 * @property {number} total_pages - Total number of pages
 */

/**
 * @typedef {Object} ChatMessage
 * @property {string} id - Message ID
 * @property {string} role - Message role (user or assistant)
 * @property {string} content - Message content
 * @property {string} [timestamp] - Message timestamp
 * @property {boolean} [interrupted] - Interrupted answer
 * @property {string[]} [attachment_types] - Sent file formats
 * @property {number} [attachment_count] - Count of files without filenames
 */

/**
 * @typedef {Object} ChatDetail
 * @property {string} id - Chat ID
 * @property {string} title - Chat title
 * @property {string} source - Conversation origin
 * @property {Object} user - Anonymous in Creator
 * @property {string} created_at - Creation timestamp
 * @property {string} updated_at - Update timestamp
 * @property {ChatMessage[]} messages - All messages in the chat
 */

/**
 * @typedef {Object} AnalyticsStats
 * @property {number} total_chats - Total number of chats
 * @property {number} unique_users - Accounts counted within each known origin
 * @property {number} api_calls - External calls with a teacher key
 * @property {number} api_calls_without_history - Calls without a saved conversation
 * @property {number} total_messages - Total messages across all chats
 * @property {number} avg_messages_per_chat - Average messages per chat
 */

/**
 * @typedef {Object} TimelineDataPoint
 * @property {string} date - Date key
 * @property {number} chat_count - Number of chats
 * @property {number} message_count - Number of messages
 */

/**
 * Helper function to get auth headers
 * @returns {Record<string, string>} Headers object with Authorization
 */
function getAuthHeaders() {
    const token = browser ? activeToken() : null;
    if (!token) {
        throw new Error('Not authenticated');
    }
    return {
        'Authorization': `Bearer ${token}`,
        'Content-Type': 'application/json'
    };
}

/**
 * @typedef {{startDate?: string, endDate?: string, userId?: string, searchContent?: string, source?: string}} ChatFilters
 */

/** @param {ChatFilters} filters */
function chatParams({ startDate, endDate, userId, searchContent, source }) {
    const params = new URLSearchParams();
    if (startDate) params.set('start_date', startDate);
    if (endDate) params.set('end_date', endDate);
    if (source) params.set('source', source);
    if (userId) params.set('user_id', userId);
    if (searchContent) params.set('search_content', searchContent);
    return params;
}

/**
 * @param {number|string} assistantId
 * @param {ChatFilters} [filters]
 */
export async function exportAssistantChats(assistantId, filters = {}) {
    const url = getApiUrl(`/analytics/assistant/${assistantId}/chats/export?${chatParams(filters)}`);
    const response = await axios.get(url, { headers: getAuthHeaders(), responseType: 'blob' });
    const type = response.headers['content-type'];
    if (typeof type !== 'string' || type.split(';')[0].trim().toLowerCase() !== 'text/csv') {
        throw new Error('Expected CSV');
    }
    const disposition = String(response.headers['content-disposition'] || '');
    const filename = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
    const anchor = document.createElement('a');
    anchor.download = filename ? decodeURIComponent(filename) : 'chats.csv';
    anchor.href = URL.createObjectURL(response.data);
    document.body.appendChild(anchor);
    try {
        anchor.click();
    } finally {
        anchor.remove();
        setTimeout(() => URL.revokeObjectURL(anchor.href), 1000);
    }
}

/**
 * Get list of chats for an assistant
 * @param {number} assistantId - Assistant ID
 * @param {Object} [options] - Filter options
 * @param {string} [options.source] - Conversation origin
 * @param {string} [options.startDate] - Filter from date (ISO format)
 * @param {string} [options.endDate] - Filter until date (ISO format)
 * @param {string} [options.userId] - Filter by user ID
 * @param {string} [options.searchContent] - Search for content in chat messages (supports SQLite wildcards % and _)
 * @param {number} [options.page=1] - Page number
 * @param {number} [options.perPage=20] - Items per page
 * @returns {Promise<ChatListResponse>}
 */
export async function getAssistantChats(assistantId, options = {}) {
    if (!browser) {
        throw new Error('This operation is only available in the browser');
    }
    
    const { page = 1, perPage = 20 } = options;
    const params = chatParams(options);
    params.set('page', page.toString());
    params.set('per_page', perPage.toString());

    const url = getApiUrl(`/analytics/assistant/${assistantId}/chats?${params.toString()}`);
    
    const response = await axios.get(url, {
        headers: getAuthHeaders()
    });
    
    return response.data;
}

/**
 * Get detailed chat conversation
 * @param {number} assistantId - Assistant ID
 * @param {string} chatId - Chat ID
 * @param {string} [source] - Origin of this conversation
 * @returns {Promise<ChatDetail>}
 */
export async function getChatDetail(assistantId, chatId, source) {
    if (!browser) {
        throw new Error('This operation is only available in the browser');
    }
    
    const query = source ? '?source=' + encodeURIComponent(source) : '';
    const url = getApiUrl('/analytics/assistant/' + assistantId + '/chats/' + encodeURIComponent(chatId) + query);
    
    const response = await axios.get(url, {
        headers: getAuthHeaders()
    });
    
    return response.data;
}

/**
 * Get usage statistics for an assistant
 * @param {number} assistantId - Assistant ID
 * @param {Object} [options] - Filter options
 * @param {string} [options.source] - Conversation origin
 * @param {string} [options.startDate] - Stats from date (ISO format)
 * @param {string} [options.endDate] - Stats until date (ISO format)
 * @returns {Promise<{assistant_id: number, period: Object, stats: AnalyticsStats}>}
 */
export async function getAssistantStats(assistantId, options = {}) {
    if (!browser) {
        throw new Error('This operation is only available in the browser');
    }
    
    const { startDate, endDate } = options;
    
    const params = new URLSearchParams();
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);
    if (options.source) params.set('source', options.source);
    
    const queryString = params.toString();
    const url = getApiUrl(`/analytics/assistant/${assistantId}/stats${queryString ? '?' + queryString : ''}`);
    
    const response = await axios.get(url, {
        headers: getAuthHeaders()
    });
    
    return response.data;
}

/**
 * Get activity timeline for an assistant
 * @param {number} assistantId - Assistant ID
 * @param {Object} [options] - Filter options
 * @param {string} [options.source] - Conversation origin
 * @param {string} [options.period='day'] - Aggregation period: day, week, or month
 * @param {string} [options.startDate] - Timeline from date (ISO format)
 * @param {string} [options.endDate] - Timeline until date (ISO format)
 * @returns {Promise<{assistant_id: number, period: string, data: TimelineDataPoint[]}>}
 */
export async function getAssistantTimeline(assistantId, options = {}) {
    if (!browser) {
        throw new Error('This operation is only available in the browser');
    }
    
    const { period = 'day', startDate, endDate } = options;
    
    const params = new URLSearchParams();
    params.append('period', period);
    if (startDate) params.append('start_date', startDate);
    if (endDate) params.append('end_date', endDate);
    if (options.source) params.set('source', options.source);
    
    const url = getApiUrl(`/analytics/assistant/${assistantId}/timeline?${params.toString()}`);
    
    const response = await axios.get(url, {
        headers: getAuthHeaders()
    });
    
    return response.data;
}

/**
 * Format a date for display
 * @param {string} isoDate - ISO date string
 * @returns {string} Formatted date string
 */
export function formatDate(isoDate) {
    if (!isoDate) return '-';
    try {
        const date = new Date(isoDate);
        return date.toLocaleDateString(undefined, {
            year: 'numeric',
            month: 'short',
            day: 'numeric',
            hour: '2-digit',
            minute: '2-digit'
        });
    } catch {
        return isoDate;
    }
}

/**
 * Format a short date for timeline/table display
 * @param {string} isoDate - ISO date string
 * @returns {string} Short formatted date
 */
export function formatShortDate(isoDate) {
    if (!isoDate) return '-';
    try {
        const date = new Date(isoDate);
        return date.toLocaleDateString(undefined, {
            month: 'short',
            day: 'numeric'
        });
    } catch {
        return isoDate;
    }
}

