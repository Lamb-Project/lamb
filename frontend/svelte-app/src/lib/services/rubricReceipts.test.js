import { expect, it, vi } from 'vitest';
vi.mock('$app/environment', () => ({browser:true}));
vi.mock('$lib/services/apiClient', () => ({apiFetch:vi.fn()}));
import { editorRubric, savedRubricId } from './rubricService.js';

it('reads the public rubric ID returned by Creator in preference to the database key', () => {
    expect(savedRubricId({success:true, rubric:{id:45, rubric_id:'lab-42'}})).toBe('lab-42');
});

it('also handles earlier saved rubric responses', () => {
    expect(savedRubricId({rubric:{rubricId:'lab-42'}})).toBe('lab-42');
    expect(savedRubricId({rubric_id:'lab-42'})).toBe('lab-42');
    expect(savedRubricId({rubricId:'lab-42'})).toBe('lab-42');
    expect(savedRubricId({id:'lab-42'})).toBe('lab-42');
    expect(savedRubricId({id:42})).toBeUndefined();
});


it('uses the saved row and its outer ID even for a copy with older nested metadata', () => {
    const data = { rubricId: 'earlier', title: 'Topic', description: 'Evidence',
        metadata: {}, criteria: [{ id: 'one', name: 'Proof', description: 'Support', weight: 1,
            levels: [{ id: 'no', label: 'No evidence', score: 0, description: 'None' }] }] };
    const saved = editorRubric({ rubric_id: 'next', rubric_data: data }, 'next');
    expect(saved).toEqual({ ...data, rubricId: 'next', metadata: {} });
    expect(data.rubricId).toBe('earlier');
    expect(editorRubric({ rubricId: 'next', rubricData: JSON.stringify(data) }, 'next')).toEqual(saved);
});

it('does not accept failed, unrelated, partial or malformed results as a save', () => {
    const data = { title: 'Topic', description: 'Evidence', metadata: {}, criteria: [] };
    const row = { rubric_id: 'one', rubric_data: data };
    expect(savedRubricId({ success: false, rubric: row })).toBeUndefined();
    expect(editorRubric({ ...row, success: false }, 'one')).toBeNull();
    expect(editorRubric(row, 'two')).toBeNull();
    expect(editorRubric({ rubric_id: 'one' }, 'one')).toBeNull();
    expect(editorRubric({ rubric_id: 'one', rubric_data: 'invalid' }, 'one')).toBeNull();
    expect(editorRubric({ rubric_id: 'one', rubric_data: '{"title":"T","criteria":[{}]}' }, 'one')).toBeNull();
});
