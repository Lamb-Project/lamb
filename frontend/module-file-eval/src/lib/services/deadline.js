/** @param {import('./assessment').Deadline} value */
export function parseDeadline(value) {
	if (value == null || value === '') return null;
	const date = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
	return Number.isFinite(date.getTime()) ? date : null;
}

/**
 * A legacy local date is a wall time. Reading it via Date first can silently
 * add an hour during the spring change. Show the original fields for review.
 * @param {import('./assessment').Deadline} value
 * @param {boolean} [review]
 * @param {string} [timeZone]
 */
export function deadlineFields(value, review = false, timeZone) {
	if (review && typeof value === 'string') {
		const wall = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(value);
		if (wall) return { date: wall[1], time: wall[2] };
	}
	const local = parseDeadline(value);
	if (!local) return { date: '', time: '' };
	if (timeZone) {
		const parts = new Intl.DateTimeFormat('sv-SE', {
			timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
			hour: '2-digit', minute: '2-digit', hourCycle: 'h23'
		}).formatToParts(local);
		const t = Object.fromEntries(parts.map(({type, value}) => [type, value]));
		return { date: [t.year, t.month, t.day].join('-'), time: t.hour + ':' + t.minute };
	}
	return {
		date: [local.getFullYear(), local.getMonth() + 1, local.getDate()]
			.map((part) => String(part).padStart(2, '0')).join('-'),
		time: local.toTimeString().slice(0, 5)
	};
}

/**
 * Description edits must leave the saved instant alone, including seconds and
 * the second occurrence of a repeated hour. Saving a legacy wall time confirms
 * the zone. Null explicitly clears both fields. Undefined omits the update.
 * @param {string} date
 * @param {string} time
 * @param {import('./assessment').Deadline} value
 * @param {boolean} [review]
 * @param {string} [timeZone]
 * @returns {number | string | null | undefined}
 */
export function deadlineUpdate(date, time, value, review = false, timeZone) {
	const original = deadlineFields(value, review, timeZone);
	if (!review && date === original.date && time === original.time) return undefined;
	if (!date && !time) return null;
	if (timeZone) return date + 'T' + time;
	const instant = new Date(date + 'T' + time);
	const local = deadlineFields(instant.getTime() / 1000);
	if (!Number.isFinite(instant.getTime()) || local.date !== date || local.time !== time) {
		throw new RangeError('Invalid local time');
	}
	return Math.floor(instant.getTime() / 1000);
}
