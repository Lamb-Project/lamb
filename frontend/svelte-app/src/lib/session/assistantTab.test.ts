import { expect, it } from 'vitest';
import { assistantTab } from './assistantTab';

it.each(['properties', 'tests', 'chat', 'edit'])('preserves %s for personal and Team links', tab => {
    expect(assistantTab(tab, false)).toBe(tab);
    expect(assistantTab(tab, true)).toBe(tab);
});

it.each([null, '', 'analytics', 'aac', 'share', 'other'])('ignores a missing or unknown tab', name => {
    expect(assistantTab(name, false)).toBeUndefined();
    expect(assistantTab(name, true)).toBeUndefined();
});

it('keeps personal activity and analysis links out of the Team workspace', () => {
    expect(assistantTab('activity', false)).toBe('analytics');
    expect(assistantTab('analysis', false)).toBe('analysis');
    expect(assistantTab('activity', true)).toBe('properties');
    expect(assistantTab('analysis', true)).toBe('properties');
});
