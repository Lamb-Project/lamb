import assert from 'node:assert/strict';

/** Check a delayed upload and a refused question through a real local activity. */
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
        const refused = 'Question without a reply';
        await box.fill(refused);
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
            // LAMB refused it before any answer. It goes back to the student and is not in the conversation.
            await page.locator('footer [role=alert]').waitFor();
            assert.equal(await page.locator('article.mine').count(), 0);
            assert.equal(await page.locator('article:not(.mine)').count(), 0);
            assert.equal(await box.inputValue(), refused);
        } finally { releaseHistory(); }
        await ready();
        assert.equal(await box.inputValue(), refused);
        assert.equal(await page.locator('article.mine').count(), 0);
        assert.equal(await page.getByRole('button', {name:refused}).count(), 0);
        assert.equal(await page.locator('article:not(.mine)').count(), 0);
        console.log('The correct file, failure feedback, early stop and UUID fallback passed.');
        // Lose the first conversation receipt and retry the same draft.
        await page.getByRole('button', {name:'New chat', exact:true}).click();
        await page.getByLabel('Assistant',{exact:true}).selectOption({label:'Algebra tutor'});
        const created = [];
        await page.route('**/chats', async route => {
            const answer = await route.fetch();
            assert.equal(answer.status(), 201);
            created.push((await answer.json()).id);
            if (created.length === 1) await route.abort();
            else await route.fulfill({response: answer});
        }, {times:2});
        const lost = {name:'lost.txt',mimeType:'text/plain',buffer:Buffer.from('Discard this copy')};
        await box.fill('Keep this draft.');
        await picker.setInputFiles(lost);
        const discard = page.locator('.discard-file').filter({hasText:lost.name});
        await discard.click();
        assert.equal(await box.inputValue(), 'Keep this draft.');
        // The server received the file. The browser never received the reply.
        let stored;
        await page.route('**/files', async route => {
            const answer = await route.fetch();
            assert.equal(answer.status(),201);
            stored = new URL(route.request().url()).href.replace(/\/files$/, '');
            await route.abort();
        }, {times:1});
        await picker.setInputFiles(lost);
        await discard.waitFor();
        assert.equal(created.length, 2);
        assert.equal(created[0], created[1]);
        const saved = async () => (await page.request.get(stored)).json();
        assert.equal((await saved()).attachments.length, 1);
        assert(await submit.isDisabled());
        // Lose the first cancellation receipt too. A second click must be safe.
        await page.route('**/uploads/*', async route => {
            const result = await route.fetch();
            assert.equal(result.status(),204);
            await route.abort();
        }, {times:1});
        await discard.click();
        await page.locator('footer [role=alert]').waitFor();
        assert(await submit.isDisabled());
        assert.equal((await saved()).attachments.length,0);
        await discard.click();
        await discard.waitFor({state:'hidden'});
        assert.equal(await box.inputValue(), 'Keep this draft.');
        assert(await submit.isEnabled());
        // Removal of a confirmed attachment can lose its response as well.
        // Leave the stale row available to retry until current history is visible.
        await picker.setInputFiles(lost);
        const row = page.locator('.pending-files').getByText(lost.name);
        await row.waitFor();
        const remove = page.locator('.pending-files button');
        await page.route('**/files/*', async route => {
            assert.equal(route.request().method(), 'DELETE');
            const answer = await route.fetch();
            assert.equal(answer.status(),204);
            await route.abort();
        }, {times:1});
        await page.route(stored, route => route.fulfill({status:503,body:'Later'}), {times:1});
        await remove.click();
        await page.locator('footer [role=alert]').waitFor();
        assert(await submit.isDisabled());
        assert.equal((await saved()).attachments.length,0);
        await remove.click();
        await row.waitFor({state:'hidden'});
        await page.locator('button.send:enabled').waitFor();
        assert.equal(await box.inputValue(), 'Keep this draft.');
        await submit.click();
        await page.locator('article:not(.mine) button.copy').waitFor();
        await ready();
        assert.equal((await saved()).attachments.length, 0);
        assert.equal(turns.at(-1).attachments.length, 0);
        assert(!(await page.locator('article:not(.mine)').first().innerText()).includes('Discard this copy'));
        console.log('One chat after a lost creation receipt. No file after two interrupted receipts and a confirmed discard.');
    } finally { await ctx.close(); }
}
