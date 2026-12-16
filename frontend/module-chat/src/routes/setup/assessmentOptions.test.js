import { expect, it } from 'vitest';
import { deadlineInput, initialOptions, submittedDeadline } from './assessmentOptions.js';
import { submittedOptions } from './submittedOptions.js';

it('posts one instant for new local times, including midnight and summer dates', () => {
    for (const input of ['2029-01-21T00:15','2029-06-02T15:40']) {
        const deadline = submittedDeadline(input);
        expect(deadline).toBe(new Date(input).toISOString());
        expect(deadlineInput(deadline)).toBe(input);
    }
});

it('matches the grading screen for seconds, milliseconds, UTC and offsets', () => {
    const value = new Date('2029-01-21T17:00:25+01:00');
    const local = deadlineInput(value.toISOString());
    for (const original of [value.getTime() / 1000, value.getTime(), value.toISOString()]) {
        expect(deadlineInput(original)).toBe(local);
        expect(submittedDeadline(local, original)).toBe('2029-01-21T16:00:25.000Z');
    }
    const offset = '2029-01-21T17:00:25+01:00';
    expect(submittedDeadline(local, offset)).toBe(offset);
});

it('keeps old wall time until explicitly changed and leaves other modules alone', () => {
    const raw = '2029-01-21T17:00';
    const old = { activity_type:'file_evaluation', setup_config:{ deadline:raw } };
    const fields = [{ name:'deadline' }];
    expect(submittedOptions('file_evaluation', fields, { deadline:raw }, [], old).deadline).toBe(raw);
    expect(submittedOptions('file_evaluation', fields, { deadline:'2029-01-21T18:00' }, [], old).deadline)
        .toBe(new Date('2029-01-21T18:00').toISOString());
    expect(submittedOptions('poll', fields, { deadline:raw }, []).deadline).toBe(raw);
    expect(initialOptions('poll', { deadline:raw })).toEqual({ deadline:raw });
});

it('rejects invalid dates and times, including normalized calendar days', () => {
    for (const input of ['','not a date','2029-01-01','2029-02-29T13:00','2029-01-21T24:00']) {
        expect(submittedDeadline(input)).toBe('');
    }
    expect(deadlineInput(null)).toBe('');
    expect(deadlineInput('not a date')).toBe('');
});

it('retains explicit placement settings for existing assignments', () => {
    for (const value of ['none','system_prompt','submission']) {
        const options = { assignment_to_evaluator:value };
        expect(initialOptions('file_evaluation', options)).toEqual(options);
    }
    for (const value of [undefined, '', null, 'unsupported']) {
        expect(initialOptions('file_evaluation', { assignment_to_evaluator:value }).assignment_to_evaluator)
            .toBe('none');
    }
});
