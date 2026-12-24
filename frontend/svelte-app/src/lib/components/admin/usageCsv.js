/**
 * @typedef {{ok:number, failed:number, input:number, output:number, used:number, estimated_usd:string|null}} Counts
 * @typedef {Counts & {name:string}} Model
 * @typedef {Counts & {models:Model[], pending:number}} Group
 * @typedef {Group & {id:number, name:string, status:string}} Activity
 * @typedef {Group & {ref:number, name:string, grouped:boolean, activities:Activity[]}} Course
 * @typedef {{name:string, course:string, students:number, used:number, refused:number, override:string}} Allocation
 * @typedef {{name:string, email:string, allowance:number|null, interval_used:number, used:number, activities:Allocation[]}} Teacher
 * @typedef {Group & {courses:Course[], teachers:Teacher[]}} Usage
 */

// Produce only the course/activity/model aggregates already visible to this admin.
// Flatten one level of totals once. Pending balances are never assigned a model.
/** @param {unknown} value */
function cell(value) {
    let text = String(value ?? '').replace(/[\u0000-\u001f\u007f]/g, ' ');
    if (/^[\s\u200b-\u200f]*[=+\-@＝＋－＠]/u.test(text)) text = "'" + text;
    return '"' + text.replaceAll('"', '""') + '"';
}

/** @param {Course[]} courses */
export function usageCsv(courses) {
    /** @type {unknown[][]} */
    const rows = [[
        'course_reference', 'course', 'activity_id', 'activity', 'status', 'source', 'model',
        'successful_requests', 'failed_requests', 'input_tokens', 'output_tokens',
        'pending_tokens', 'total_tokens', 'estimated_usd'
    ]];
    for (const course of courses) {
        for (const a of course.activities) {
            const prefix = [course.ref, course.name, a.id, a.name, a.status];
            for (const m of a.models) {
                rows.push([...prefix, 'logged', m.name, m.ok, m.failed, m.input, m.output, 0, m.used, m.estimated_usd]);
            }
            if (a.pending) rows.push([...prefix, 'pending', '', '', '', '', '', a.pending, a.pending, '']);
            if (!a.pending && !a.models.length) rows.push([...prefix, 'empty', '', 0, 0, 0, 0, 0, 0, 0]);
        }
    }
    return rows.map(row => row.map(cell).join(',')).join('\r\n') + '\r\n';
}

/** @param {Course[]} courses */
export function downloadUsage(courses) {
    const blob = new Blob([usageCsv(courses)], {type:'text/csv;charset=utf-8'});
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.download = 'llm-access-usage.csv';
    anchor.href = url;
    document.body.append(anchor);
    try {
        anchor.click();
    } finally {
        anchor.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
}
