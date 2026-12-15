import { expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/svelte';
import '@testing-library/jest-dom/vitest';
import TokenDealerSettings from './TokenDealerSettings.svelte';

vi.mock('$lib/services/tokenDealerService', () => ({
    getTokenDealerSettings: async () => ({ settings: {
        enabled: true, policy: 'per_student', models: ['model'], teacher_allowances: {},
        slot_minutes: 10, timezone: 'UTC'
    }}),
    saveTokenDealerSettings: vi.fn(),
    getTokenDealerUsage: async () => ({ teachers: [{
        name: 'Teacher', email: 'test@example.invalid', activities: [
            { name: 'Lab', students: 3, used: 400, refused: 2, override: 'auto' }
        ]
    }]})
}));

it('explains which email counts and describes logged failures without guessing their cause', async () => {
    render(TokenDealerSettings);
    expect(await screen.findByText(/An email exception applies/)).toBeInTheDocument();
    expect(await screen.findByText(/2 failed/)).toBeInTheDocument();
    expect(screen.getByText(/including provider errors/)).toBeInTheDocument();
    expect(screen.queryByText(/2 refused/)).not.toBeInTheDocument();
});
