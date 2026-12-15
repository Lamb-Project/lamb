import { afterEach, expect, it } from 'vitest';
import { cleanup, render, screen, fireEvent } from '@testing-library/svelte';
import { rubricStore } from '$lib/stores/rubricStore.svelte.js';
import RubricTable from './RubricTable.svelte';

function current() {
	const rubric = rubricStore.rubric;
	if (!rubric) throw new Error('Expected the edited rubric');
	return rubric;
}

function show(first = [2,1,0], second = [2,0,1]) {
	const criteria = [first, second].map((scores, row) => ({
		id: 'row-' + row, name: 'Criterion ' + row, weight: 50, description: 'Criteria ' + row,
		levels: scores.map((score,n) => ({
			id: row + '-' + n, label: score ? 'Points' : 'Missing',
			description: 'Cell ' + row + '-' + n, score
		}))
	}));
	rubricStore.loadRubric({title:'Levels', description:'Proof', criteria, metadata:{}});
	return render(RubricTable, { isEditMode: true });
}

afterEach(() => {
	cleanup();
	rubricStore.reset();
});

it('preserves zero, intentional ties, differently ordered levels and extra cells', () => {
	show([2,1,1,0], [1,2,0,4]);
	expect(screen.getByText('Missing (0)')).toBeTruthy();
	expect(screen.getAllByText('Points (1)')).toHaveLength(2);
	for (const i of [0,1,2,3]) {
		expect(screen.getByText('Cell 0-'+i)).toBeTruthy();
		expect(screen.getByText('Cell 1-'+i)).toBeTruthy();
	}
});

it('deletes only the selected cells after confirmation and respects the two-level minimum', async () => {
	show();
	const button = screen.getByText('Missing (0)').closest('th')?.querySelector('button');
	if (!button) throw new Error('Missing column action');
	await fireEvent.click(button);
	expect(screen.getByText('Missing (0)')).toBeTruthy();
	await fireEvent.click(screen.getByRole('button',{name:'Remove'}));
	expect(screen.queryByText('Missing (0)')).toBeNull();
	expect(screen.queryByText('Cell 0-2')).toBeNull();
	expect(screen.queryByText('Cell 1-1')).toBeNull();
	expect(screen.getByText('Cell 1-2')).toBeTruthy();
	expect(screen.queryByTitle('Remove this level')).toBeNull();
});

it('cancels a missing level without modifying history, then saves that cell on the first blur', async () => {
	show([2,0], [2,1,0]);
	await fireEvent.click(screen.getByText('No description'));
	let field = screen.getByRole('textbox');
	await fireEvent.keyDown(field, { key:'Escape' });
	expect(rubricStore.canUndo).toBe(false);
	expect(current().criteria[0].levels).toHaveLength(2);
	await fireEvent.click(screen.getByText('No description'));
	field = screen.getByRole('textbox');
	await fireEvent.input(field, { target:{value:'Evidence for one point'} });
	await fireEvent.blur(field);
	expect(screen.getByText('Evidence for one point')).toBeTruthy();
	expect(current().criteria[0].description).toBe('Criteria 0');
	expect(current().criteria[0].levels.at(-1)?.score).toBe(1);
	expect(rubricStore.history).toHaveLength(2);
});

it('keeps new columns distinct on repeated additions', async () => {
	show([5,4,0],[4,0,5]);
	await fireEvent.click(screen.getByText('Add Level'));
	await fireEvent.click(screen.getByText('Add Level'));
	expect(current().criteria.map(c=>new Set(c.levels.map(l=>l.score)).size)).toEqual([5,5]);
});
