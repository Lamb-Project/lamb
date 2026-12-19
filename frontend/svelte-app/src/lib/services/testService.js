// Routed through the centralized apiJson so 401 triggers global session
// recovery instead of leaving the test UI in a permanent error state. (#352)
import { apiJson as apiFetch } from '$lib/services/apiClient';

/**
 * Prepare one question through the normal prompt and retrieval pipeline.
 * This never saves a scenario, chat, or run.
 * @param {number|string} assistantId
 * @param {string} question
 */
export async function inspectQuestion(assistantId, question) {
	const response = await apiFetch('/assistant/' + assistantId + '/chat/completions', {
		method: 'POST',
		body: JSON.stringify({
			messages: [{ role: 'user', content: question }],
			stream: false, debug_bypass: true, persist_chat: false
		})
	});
	if (response.model !== 'debug-bypass' || !Array.isArray(response.prepared_messages)) {
		throw new Error('No prepared messages returned');
	}
	return response.prepared_messages;
}

/**
 * List test cases for an assistant.
 * @param {number} assistantId
 * @returns {Promise<Array>}
 */
export async function getScenarios(assistantId) {
	return apiFetch(`/assistant/${assistantId}/tests/scenarios`);
}

/**
 * Create a test case.
 * @param {number} assistantId
 * @param {Object} scenario
 * @returns {Promise<Object>}
 */
export async function createScenario(assistantId, scenario) {
	return apiFetch(`/assistant/${assistantId}/tests/scenarios`, {
		method: 'POST',
		body: JSON.stringify(scenario),
	});
}

/**
 * Delete a test case.
 * @param {number} assistantId
 * @param {string} scenarioId
 * @returns {Promise<Object>}
 */
export async function deleteScenario(assistantId, scenarioId) {
	return apiFetch(`/assistant/${assistantId}/tests/scenarios/${scenarioId}`, {
		method: 'DELETE',
	});
}

/**
 * Run test cases.
 * @param {number} assistantId
 * @param {Object} [options]
 * @param {string} [options.scenarioId] - Run a specific test case
 * @param {boolean} [options.bypass] - Debug bypass mode (zero tokens)
 * @returns {Promise<Object>}
 */
export async function runTests(assistantId, options = {}) {
	const body = {};
	if (options.scenarioId) body.scenario_id = options.scenarioId;
	if (options.bypass) body.debug_bypass = true;
	return apiFetch(`/assistant/${assistantId}/tests/run`, {
		method: 'POST',
		body: JSON.stringify(body),
	});
}

/**
 * List test runs for an assistant.
 * @param {number} assistantId
 * @param {number} [limit=20]
 * @returns {Promise<Array>}
 */
export async function getRuns(assistantId, limit = 20) {
	return apiFetch(`/assistant/${assistantId}/tests/runs?limit=${limit}`);
}

/**
 * Get full test run details.
 * @param {number} assistantId
 * @param {string} runId
 * @returns {Promise<Object>}
 */
export async function getRunDetail(assistantId, runId) {
	return apiFetch(`/assistant/${assistantId}/tests/runs/${runId}`);
}

/**
 * Submit an evaluation for a test run.
 * @param {number} assistantId
 * @param {string} runId
 * @param {Object} evaluation
 * @param {'good'|'bad'|'mixed'} evaluation.verdict
 * @param {string} [evaluation.notes]
 * @returns {Promise<Object>}
 */
export async function evaluateRun(assistantId, runId, evaluation) {
	return apiFetch(`/assistant/${assistantId}/tests/runs/${runId}/evaluate`, {
		method: 'POST',
		body: JSON.stringify(evaluation),
	});
}

/**
 * List evaluations for an assistant.
 * @param {number} assistantId
 * @returns {Promise<Array>}
 */
export async function getEvaluations(assistantId) {
	return apiFetch(`/assistant/${assistantId}/tests/evaluations`);
}
