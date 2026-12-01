import { describe, it, expect, vi, beforeEach } from 'vitest';
vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));
import { apiFetch } from '$lib/services/apiClient';
import { disableOrgUsersBulk, enableOrgUsersBulk } from './adminService';

describe('bulk actions of an organization admin (#615)', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		apiFetch.mockResolvedValue({ ok: true, json: async () => ({ success: true }) });
	});
	it('call the organization-admin endpoints, not the system-admin ones', async () => {
		await disableOrgUsersBulk('t', [4, 5]);
		expect(apiFetch.mock.lastCall[0]).toBe('/admin/org-admin/users/disable-bulk');
		expect(JSON.parse(apiFetch.mock.lastCall[1].body)).toEqual({ user_ids: [4, 5] });
		await enableOrgUsersBulk('t', [6]);
		expect(apiFetch.mock.lastCall[0]).toBe('/admin/org-admin/users/enable-bulk');
	});
	it('name the organization when a system admin manages another one', async () => {
		await disableOrgUsersBulk('t', [4], 'qa-org');
		expect(apiFetch.mock.lastCall[0]).toBe('/admin/org-admin/users/disable-bulk?org=qa-org');
	});
});
