// Run with node --test testing/assessment-names.test.mjs from the checkout.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { activitiesText } from '../frontend/svelte-app/src/lib/utils/activities.js';

function read(path) {
    return readFileSync(new URL('../' + path, import.meta.url), 'utf8');
}

for (const [locale, title] of Object.entries({
    en: 'Supervised Assessment', es: 'Evaluación supervisada',
    ca: 'Avaluació supervisada', eu: 'Ebaluazio gainbegiratua'
})) {
    test(locale + ' uses one name in setup, Creator and both assessment views', () => {
        const labels = app => JSON.parse(read('frontend/' + app + '/src/lib/locales/' + locale + '.json'));
        assert.equal(labels('module-chat').setupHub.supervisedAssessment, title);
        assert.equal(activitiesText(locale).file_evaluation, title);
        const activity = labels('module-file-eval').fileEval;
        assert.equal(activity.activityName, title);
        assert.equal(activity.grading.title.split(':')[0], title);
    });
}

test('the teacher FAQ names the option offered by the LMS setup page', () => {
    const faq = read('Documentation/FAQ.md');
    const activity = activitiesText('en').file_evaluation;
    assert.ok(faq.includes('**' + activity + '**'), 'Missing visible activity name');
    assert.doesNotMatch(faq, /choose (?:\*\*)?(?:file[ -]evaluation|lamba)\b/i);
    assert.ok(faq.includes('**Rubrics**'));
});
