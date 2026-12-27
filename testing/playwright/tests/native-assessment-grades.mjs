import assert from 'node:assert/strict';

const PDF = Buffer.from(`%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj
trailer<</Root 1 0 R>>
%%EOF
`);

/** Two teachers with their own LMS accounts edit the same grade in their own browsers (#830). */
export async function checkGradeConflicts(browser, base, sign) {
    const action = new URL('/lamb/v1/lti/launch', base).href;

    async function enter(resource, role, person) {
        const context = await browser.newContext({locale:'en-US', viewport:{width:1100,height:1000}});
        await context.route('**/*', r => new URL(r.request().url()).origin === base.origin ? r.continue() : r.abort());
        const page = await context.newPage();
        page.setDefaultTimeout(12000);
        const fields = sign(resource, role, person);
        await page.goto(base.href);
        await page.evaluate(({action, fields}) => {
            const form = Object.assign(document.createElement('form'), {method:'POST', action});
            for (const [name, value] of Object.entries(fields)) {
                form.append(Object.assign(document.createElement('input'), {type:'hidden', name, value}));
            }
            document.body.append(form); form.submit();
        }, {action, fields});
        await page.waitForURL(role === 'Learner' ? '**/m/file-eval/upload**' : '**/m/file-eval/grading**');
        return {context, page, lmsUser:fields.user_id};
    }

    /** The grade that a teacher sees after opening the page again. */
    async function saved({page}) {
        await page.reload();
        const card = page.locator('[data-review-submission]');
        await card.getByRole('button', {name:'Edit Grade', exact:true}).waitFor();
        return (await card.innerText()).replace(/\s+/g, ' ');
    }

    /** Type a grade and save it. @returns the status and body of LAMB's reply */
    async function save({page}, score, feedback) {
        if (score !== undefined) await page.locator('#review-finalScore').fill(String(score));
        if (feedback !== undefined) await page.locator('#review-comment').fill(feedback);
        const [reply] = await Promise.all([
            page.waitForResponse(r => r.request().method() === 'POST' && r.url().includes('/grades/')),
            page.locator('[data-review-submission]').getByRole('button', {name:'Save', exact:true}).click()
        ]);
        return {status:reply.status(), body:await reply.json()};
    }
    const edit = ({page}) => page.locator('[data-review-submission]').getByRole('button', {name:'Edit Grade', exact:true}).click();

    async function twoTeachers(resource, check) {
        const people = [];
        const add = async (...who) => { const person = await enter(...who); people.push(person); return person; };
        try {
            const student = await add(resource, 'Learner', 'Assessed Student');
            await student.page.locator('input[type=file]').first().setInputFiles({name:'report.pdf', mimeType:'application/pdf', buffer:PDF});
            await student.page.getByRole('button', {name:'Submit', exact:true}).first().click();
            await student.page.getByText('report.pdf').first().waitFor();
            const first = await add(resource, 'Instructor', 'Configuring Teacher');
            const covering = await add(resource, 'Instructor', 'Covering Teacher');
            assert.notEqual(first.lmsUser, covering.lmsUser);
            assert.equal(new URL(first.page.url()).searchParams.get('activity_id'), new URL(covering.page.url()).searchParams.get('activity_id'));
            await check(first, covering);
        } finally { for (const {context} of people) await context.close(); }
    }

    /** The first teacher's late save is refused, and both grades are on the screen. */
    async function refused(first, late, theirs, mine) {
        assert.equal(late.status, 409);
        assert.equal(late.body.detail.code, 'grade_changed');
        const notice = first.page.locator('[data-saved-grade]');
        await notice.waitFor();
        const text = await notice.innerText();
        assert(text.includes(`${theirs[0]}/10`) && text.includes(theirs[1]), text);
        assert.equal(await first.page.locator('#review-finalScore').inputValue(), String(mine[0]));
        assert.equal(await first.page.locator('#review-comment').inputValue(), mine[1]);
    }

    for (const again of [false, true]) {
        await twoTeachers(again ? 'grades-second-save' : 'grades-cancel', async (first, covering) => {
            await edit(first); await edit(covering);
            assert.equal((await save(covering, 7, 'Good method.')).status, 200);
            const late = await save(first, 6, 'Units are missing.');
            await refused(first, late, [7, 'Good method.'], [6, 'Units are missing.']);
            let kept = await saved(covering);
            assert(kept.includes('7/10') && kept.includes('Good method.'), kept);
            if (again) {
                assert.equal((await save(first)).status, 200);
            } else {
                await first.page.locator('[data-review-submission]').getByRole('button', {name:'Cancel', exact:true}).click();
            }
            const [score, feedback] = again ? ['6/10', 'Units are missing.'] : ['7/10', 'Good method.'];
            for (const teacher of [first, covering]) {
                kept = await saved(teacher);
                assert(kept.includes(score) && kept.includes(feedback), kept);
            }
        });
    }
    await twoTeachers('grades-feedback', async (first, covering) => {
        await edit(covering);
        assert.equal((await save(covering, 7, 'First feedback.')).status, 200);
        assert((await saved(first)).includes('First feedback.'));
        await saved(covering);
        await edit(first); await edit(covering);
        assert.equal((await save(covering, undefined, 'Second feedback.')).status, 200);
        await refused(first, await save(first, undefined, 'My feedback.'), [7, 'Second feedback.'], [7, 'My feedback.']);
        const kept = await saved(covering);
        assert(kept.includes('7/10') && kept.includes('Second feedback.') && !kept.includes('My feedback.'), kept);
    });
    console.log('Two teachers with one grade: passed');
}
