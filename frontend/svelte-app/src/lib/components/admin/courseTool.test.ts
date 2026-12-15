import { describe, expect, it } from 'vitest';
import { confirmed, readSettings, submission } from './courseTool';

const config = { source: 'environment', oauth_consumer_key: 'campus',
    oauth_consumer_secret_set: true, launch_url: null, updated_at: null };

describe('course tool', () => {
    it('uses the configuration flag and projects only fields needed by the form', () => {
        expect(readSettings({ ...config, extra: 'ignored', oauth_consumer_secret_masked: '********' }))
            .toEqual(config);
        expect(readSettings({ ...config, oauth_consumer_secret_masked: '********',
            oauth_consumer_secret_set: false })?.oauth_consumer_secret_set).toBe(false);
    });
    it('understands the two older placeholders without reflecting their text', () => {
        const previous = { source: 'database', oauth_consumer_key: 'campus' };
        expect(readSettings({ ...previous, oauth_consumer_secret_masked: '********' })?.oauth_consumer_secret_set).toBe(true);
        expect(readSettings({ ...previous, oauth_consumer_secret_masked: '(not set)' })?.oauth_consumer_secret_set).toBe(false);
    });
    it.each([null, {}, [], { ...config, source: null }, { ...config, oauth_consumer_secret_set: 'yes' },
        { ...config, launch_url: 6 }, { ...config, updated_at: 'unknown' }])('rejects malformed configuration', data => {
        expect(readSettings(data)).toBeNull();
    });
    it('requires both fields for a change and matches the returned key', () => {
        expect(submission('campus', '  ')).toBeNull();
        expect(submission(' ', 'example')).toBeNull();
        expect(submission(' campus ', ' example ')).toEqual({ oauth_consumer_key: 'campus', oauth_consumer_secret: 'example' });
        expect(confirmed({ success: true, oauth_consumer_key: 'campus' }, 'campus')).toBe(true);
        expect(confirmed({ success: false, oauth_consumer_key: 'campus' }, 'campus')).toBe(false);
        expect(confirmed({ success: true, oauth_consumer_key: 'other' }, 'campus')).toBe(false);
        expect(confirmed(null, 'campus')).toBe(false);
    });
});
