import test from 'node:test';
import assert from 'node:assert/strict';
import { deadlineFields, deadlineUpdate, parseDeadline } from '../src/lib/services/deadline.js';

// Exercise both clock changes even on a CI host set to UTC.
process.env.TZ = 'Europe/Madrid';

test('a description edit leaves sub-minute deadlines and both repeated hours alone', () => {
	for (const offset of ['+02:00', '+01:00']) {
		const time = '2026-10-25T02:30:59.600' + offset;
		for (const value of [time, Date.parse(time), Date.parse(time) / 1000]) {
			const fields = deadlineFields(value);
			assert.deepEqual(fields, { date: '2026-10-25', time: '02:30' });
			const deadline = deadlineUpdate(fields.date, fields.time, value);
			assert.equal(JSON.stringify({ deadline }), '{}');
		}
	}
	assert.equal(deadlineUpdate('', '', null), undefined);
});

test('a new local time becomes an instant, clearing the time removes the deadline', () => {
	assert.equal(deadlineUpdate('2026-06-03', '11:47', null), Date.parse('2026-06-03T09:47Z') / 1000);
	assert.equal(deadlineUpdate('', '', '2026-06-03T09:47Z'), null);
	assert.equal(parseDeadline(1e12)?.toISOString(), new Date(1e12).toISOString());
});

test('confirming a legacy date uses the displayed zone and rejects a missing hour', () => {
	assert.equal(deadlineUpdate('2026-01-03', '11:47', '2026-01-03T11:47', true),
		Date.parse('2026-01-03T10:47Z') / 1000);
	const legacy = '2026-03-29T02:10';
	assert.deepEqual(deadlineFields(legacy, true), { date: '2026-03-29', time: '02:10' });
	assert.throws(() => deadlineUpdate('2026-03-29', '02:10', legacy, true), RangeError);
	assert.throws(() => deadlineUpdate('2026-02-29', '09:00', null), RangeError);
});
