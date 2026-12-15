import { describe, expect, it } from 'vitest';
import { chatEvent, visionSupport } from './visionInput';

describe('model image support', () => {
    const yes = {capabilities:{vision_input:true}};
    const no = {capabilities:{vision_input:false}};
    it('prefers the selected model to the general connector setting', () => {
        expect(visionSupport('openai',yes,no)).toBe('unsupported');
        expect(visionSupport('custom',no,yes)).toBe('supported');
        expect(visionSupport('banana_img',yes,no)).toBe('unsupported');
    });
    it('keeps undeclared support distinct from a text-only declaration', () => {
        expect(visionSupport('openai',undefined,null)).toBe('unconfirmed');
        expect(visionSupport('openai',no,undefined)).toBe('unsupported');
        expect(visionSupport('banana_img',undefined,null)).toBe('supported');
        expect(visionSupport('other',null,undefined)).toBe('unavailable');
    });
    it('allows the teacher to see the image error without exposing provider details', () => {
        expect(() => chatEvent('{"error":{"code":"imageRejected","message":"Private"}}')).toThrow(/^imageRejected$/);
        expect(() => chatEvent('{"error":{"code":"Private"}}')).toThrow(/^failed$/);
    });
    it('keeps ordinary stream data and ignores malformed chunks', () => {
        expect(chatEvent('{"choices":[{"delta":{"content":"yes"}}]}').choices[0].delta.content).toBe('yes');
        expect(chatEvent('{')).toBeUndefined();
    });
});
