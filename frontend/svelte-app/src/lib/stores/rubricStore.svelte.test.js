import { beforeEach, describe, expect, it } from 'vitest';
import { rubricStore as store, rubricColumns } from './rubricStore.svelte.js';

function current() {
	const rubric = store.rubric;
	if (!rubric) throw new Error('Expected the edited rubric');
	return rubric;
}

/** @param {string} id @param {number[]} scores */
function criterion(id, scores) {
	return { id, name: id, description: id, weight: 50,
		levels: scores.map((score, n) => ({
			id: id + '-' + n, label: 'Band ' + n, score, description: id + ' indicator ' + n
		})) };
}

function load(first = [2, 1, 0], second = [2, 0, 1]) {
	store.loadRubric({ title: 'Sample', description: 'Evidence and explanation',
		metadata: {}, maxScore: 2, scoringType: 'points',
		criteria: [criterion('a', first), criterion('b', second)] });
}

describe('rubric editing history', () => {
	beforeEach(() => load());
	it('undoes one change at a time and redoes the latest edit', () => {
		store.updateCell('a', 'a-1', 'description', 'First edit');
		store.updateCriterion('a', { name: 'Second edit' });
		store.undo();
		expect(current().criteria[0].name).toBe('a');
		expect(current().criteria[0].levels[1].description).toBe('First edit');
		store.undo();
		expect(current().criteria[0].levels[1].description).toBe('a indicator 1');
		store.redo();
		store.redo();
		expect(current().criteria[0].name).toBe('Second edit');
	});
	it('resets redo after a new edit and caps history at 50 snapshots', () => {
		for (let n = 0; n < 60; n++) store.updateRubric({title:'Version ' + n});
		expect(store.history).toHaveLength(50);
		store.undo();
		expect(current().title).toBe('Version 58');
		store.updateMetadata({subject:'Computing'});
		expect(store.canRedo).toBe(false);
		store.undo();
		store.redo();
		expect(current().metadata.subject).toBe('Computing');
	});
	it('leaves history alone when a target no longer exists', () => {
		store.updateCell('a', 'gone', 'description', 'Unreachable');
		store.removeCriterion('gone');
		expect(store.canUndo).toBe(false);
	});
});


describe('level columns', () => {
	it('removes zero scores from the right cells across different row IDs and order', () => {
		load();
		const original = store.getRubricData();
		const zero = rubricColumns(current().criteria).find(c => c.score === 0);
		if (!zero) throw new Error('Zero-point level missing');
		expect(zero.cells.map(c=>c?.id)).toEqual(['a-2','b-1']);
		store.removeLevel(zero.key);
		expect(current().criteria.map(c=>c.levels.map(l=>l.score))).toEqual([[2,1],[2,1]]);
		store.undo();
		expect(store.getRubricData()).toEqual(original);
		store.redo();
		expect(current().criteria[1].levels).toHaveLength(2);
	});
	it('shows levels present only in later rows and preserves intentional ties', () => {
		load([4,3,3,0], [4,2,3,0]);
		const columns = rubricColumns(current().criteria);
		expect(columns.map(c=>c.score)).toEqual([4,3,3,0,2]);
		expect(columns[2].cells[0]?.id).toBe('a-2');
		expect(columns[2].cells[1]).toBeUndefined();
		expect(columns[4].cells[1]?.id).toBe('b-1');
		store.removeLevel(columns[2].key);
		expect(current().criteria[0].levels.map(l=>l.id)).toEqual(['a-0','a-1','a-3']);
		expect(current().criteria[1].levels).toHaveLength(4);
	});
	it('blocks removal below two levels while permitting unrelated extra cells', () => {
		load([4,0],[4,2,0]);
		const before = store.getRubricData();
		store.removeLevel('0/0');
		store.removeLevel('9/0');
		expect(store.getRubricData()).toEqual(before);
		expect(store.canUndo).toBe(false);
		store.removeLevel('2/0');
		expect(current().criteria.map(c=>c.levels.length)).toEqual([2,2]);
	});
});
