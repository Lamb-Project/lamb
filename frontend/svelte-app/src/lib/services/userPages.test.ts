import { beforeEach, describe, expect, it, vi } from 'vitest';
import { apiFetch } from '$lib/services/apiClient';
import { getUsers } from './adminService';

vi.mock('$lib/services/apiClient', () => ({ apiFetch: vi.fn() }));

const options = {
	page: 3, limit: 25, sortBy: 'organization.name', order: 'desc', search: ' Á %_ & ',
	type: 'creator', enabled: 'false', organization: '8'
};

describe('system directory pages', () => {
	beforeEach(() => {
		vi.clearAllMocks();
		vi.mocked(apiFetch).mockResolvedValue(new Response('{"success":true}'));
	});
	it('combines the criteria for regular Creators before requesting a page', async () => {
		const { signal } = new AbortController();
		await getUsers('session', options, signal);
		const [path, init] = vi.mocked(apiFetch).mock.calls[0];
		const url = new URL(String(path), 'https://test.invalid');
		expect(url.pathname).toBe('/admin/users/list');
		expect(Object.fromEntries(url.searchParams)).toEqual({
			limit: '25', offset: '50', search: 'Á %_ &', organization_id: '8',
			enabled: 'false', role: 'user', user_type: 'creator', auth_provider: 'non_lti',
			sort_by: 'organization', sort_order: 'desc'
		});
		expect(init).toMatchObject({ token: 'session', signal });
	});

	it.each([['admin', 'role'], ['lti_creator', 'auth_provider'], ['end_user', 'user_type']])(
		'translates the %s option and omits unused filters', async (type, key) => {
			await getUsers('session', { ...options, type, enabled: '', search: '', organization: '' });
			const url = new URL(String(vi.mocked(apiFetch).mock.calls[0][0]), 'https://test.invalid');
			expect(Object.fromEntries(url.searchParams)).toEqual({
				limit: '25', offset: '50', sort_by: 'organization', sort_order: 'desc', [key]: type
			});
		}
	);
});
