/** @param {{student_name?: string | null, student_id?: string} | undefined} person */
export function learnerLabel(person) {
	const label = (person?.student_name || '').trim();
	if (label) return label;
	const id = (person?.student_id || '').trim();
	return /^[0-9a-f]{32}@assessment\.invalid$/.test(id) ? '#' + id.slice(0, 8) : id || '-';
}
