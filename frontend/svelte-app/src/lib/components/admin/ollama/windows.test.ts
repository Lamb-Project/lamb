import { describe, expect, it } from 'vitest';
import { contextChoices } from './windows';

describe('Ollama per-model windows', () => {
    it('never sends a replacement with an unrelated edit', () => {
        const form = contextChoices(['math:1', 'math:1', 'small'], {'math:1': 8192}, 4096, {})!;
        expect(form.rows.map(row => row.input)).toEqual(['8192', '']);
        expect(form.patch).toEqual({});
    });

    it('preserves inactive model values when editing a different one', () => {
        const form = contextChoices(['math:1'], {absent: 2048}, 4096, {'math:1': ' 32768 '})!;
        expect(form.rows.map(row => row.active)).toEqual([true, false]);
        expect(form.patch).toEqual({ollama_context_windows: {'math:1': 32768, absent: 2048}});
    });

    it('supports removing the last override when discovery is unavailable', () => {
        const form = contextChoices(undefined, {absent: 2048}, 4096, {absent: ''})!;
        expect(form.invalid).toBe(false);
        expect(form.patch).toEqual({ollama_context_windows: {}});
    });

    it.each(['-3', '0', '3.2', '4e4', 'NaN', '65536 tokens', '2147483648'])('blocks %s', input => {
        const form = contextChoices(['math'], {}, 4096, {math: input})!;
        expect(form.invalid).toBe(true);
        expect(form.patch).toEqual({});
    });

    it('ignores inherited property names without confusing them with model windows', () => {
        const form = contextChoices(['constructor', '__proto__'], {}, 4096, {['__proto__']: '8192'})!;
        expect(form.rows.map(row => row.input)).toEqual(['', '8192']);
        expect(JSON.stringify(form.patch)).toBe('{"ollama_context_windows":{"__proto__":8192}}');
    });

    it('hides unsupported or corrupted settings instead of clearing them on the next save', () => {
        expect(contextChoices(['math'], undefined, undefined, {})).toBeNull();
        expect(contextChoices(['math'], {unknown: true}, 4096, {})).toBeNull();
    });
});
