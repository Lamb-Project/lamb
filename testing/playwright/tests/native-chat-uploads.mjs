import assert from 'node:assert/strict';

/** Check a delayed upload and an unanswered question through a real local activity. */
export async function checkStudentFiles(browser, base, launch) {
    const ctx = await browser.newContext({locale:'en-US'});
    await ctx.route('**/*', route => new URL(route.request().url()).origin === base.origin ? route.continue() : route.abort());
    try {
        const page = await ctx.newPage();
        page.setDefaultTimeout(12000);
        // Browser support on HTTP classroom networks can be limited to getRandomValues.
        await page.addInitScript(() => Object.defineProperty(globalThis.crypto, 'randomUUID', {value:undefined}));
        await launch(page, 'file-seminar', 'Learner', 'File learner');
        const box = page.getByRole('textbox', {name:'Message',exact:true});
        const picker = page.locator('input.file-picker');
        const submit = page.locator('button.send');
        const ready = () => page.locator('.composer textarea:enabled').waitFor();
        const turns = [];
        page.on('request', r => { if (r.url().endsWith('/turn')) turns.push(r.postDataJSON()); });
        await page.getByLabel('Assistant',{exact:true}).selectOption({label:'Algebra tutor'});
        await box.fill('Read the attached worksheet.');
        let release, reached;
        const wait = new Promise(resolve => { release = resolve; });
        const began = new Promise(resolve => { reached = resolve; });
        await page.route('**/files', async route => {
            reached();
            await wait;
            await route.continue();
        }, {times:1});
        const name = 'worksheet.txt';
        const text = 'Fresh worksheet content.';
        await picker.setInputFiles({name, mimeType:'text/plain', buffer:Buffer.from(text)});
        await began;
        try {
            assert(await submit.isDisabled());
            assert(await page.locator('button.new').isDisabled());
            await box.press('Enter');
            assert.equal(turns.length, 0);
            assert.equal(await box.inputValue(), 'Read the attached worksheet.');
        } finally { release(); }
        await page.locator('.pending-files').getByText(name).waitFor();
        await submit.click();
        await page.locator('article:not(.mine) button.copy').waitFor();
        assert.equal(turns.length, 1);
        assert.equal(turns[0].attachments.length, 1);
        assert.match(turns[0].request_id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
        assert((await page.locator('article:not(.mine)').first().innerText()).includes(text));

        await box.fill('Next question');
        await picker.setInputFiles({name:'invalid.exe',mimeType:'application/octet-stream',buffer:Buffer.from('bad')});
        await page.locator('footer [role=alert]').waitFor();
        assert(await submit.isDisabled());
        await box.press('Enter');
        assert.equal(turns.length, 1);
        await page.locator('.discard-file').click();
        // Simulate losing the response after the assistant's reply was saved.
        await page.route('**/turn', async route => {
            const result = await route.fetch();
            assert(result.ok());
            await route.abort();
        }, {times:1});
        await box.press('Enter');
        await page.locator('article:not(.mine) button.copy').nth(1).waitFor();
        assert.equal(turns.length, 2);
        assert.equal(turns[1].attachments.length, 0);
        assert.equal(await page.locator('footer [role=alert]').count(), 0);
        assert.equal(await box.inputValue(), '');

        // An early Stop can arrive before the first byte even reaches the server.
        await page.route('**/turn', async route => {
            await page.getByRole('button', {name:'Stop',exact:true}).click();
            await route.abort();
        }, {times:1});
        await box.fill('Not delivered');
        await box.press('Enter');
        await ready();
        assert.equal(await box.inputValue(), 'Not delivered');
        assert.equal(await page.locator('article.mine').count(), 2);

        await page.locator('button.new').click();
        await page.getByLabel('Assistant',{exact:true}).selectOption({label:'Unavailable tutor'});
        await box.fill('Question without a reply');
        // The refreshed transcript must replace the streaming preview even while
        // the conversation list is still loading.
        let releaseHistory;
        const holdHistory = new Promise(resolve => { releaseHistory = resolve; });
        await page.route('**/history', async route => {
            await holdHistory;
            await route.continue();
        }, {times:1});
        try {
            await Promise.all([page.waitForRequest('**/history'), box.press('Enter')]);
            await page.locator('footer [role=alert]').filter({hasText:'Your question was saved'}).waitFor();
            assert.equal(await page.locator('article.mine').count(), 1);
            assert.equal(await page.locator('article:not(.mine)').count(), 0);
            assert.equal(await box.inputValue(), '');
        } finally { releaseHistory(); }
        await ready();
        assert.equal(await page.locator('article.mine').count(), 1);
        assert.equal(await page.locator('article:not(.mine)').count(), 0);
        console.log('The correct file, failure feedback, early stop and UUID fallback passed.');
    } finally { await ctx.close(); }
}
