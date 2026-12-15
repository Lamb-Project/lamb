import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

async function download(page, control, expected) {
    const direct = await control.getAttribute('href');
    const [download, request] = await Promise.all([
        page.waitForEvent('download', { timeout: 10000 }),
        direct ? null : page.waitForRequest(r => new URL(r.url()).pathname.endsWith('/chats/export'), { timeout: 10000 }),
        control.click()
    ]);
    assert.match(download.suggestedFilename(), /-chats-\d{4}-\d{2}-\d{2}\.csv$/);
    const bytes = await readFile(await download.path());
    assert.deepEqual([...bytes.subarray(0, 3)], [239, 187, 191]);
    const csv = bytes.toString('utf8');
    assert(csv.includes('on_current_branch,role,timestamp,model,content'));
    assert(csv.includes(expected));
    const url = new URL(request ? request.url() : download.url());
    assert(url.pathname.endsWith('/chats/export'));
    const query = url.searchParams;
    assert(!query.has('page') && !query.has('per_page'));
    return { csv, query };
}

export async function checkChatDownloads(browser, base, dashboard, chat, prompt, learner, named) {
    const csvLink = dashboard.getByRole('link', {name:'Export CSV', exact:true});
    await dashboard.locator('select').filter({hasText:'All Assistants'}).selectOption(String(chat.assistant_id));
    const file = await download(dashboard, csvLink, prompt);
    assert.equal(file.query.get('assistant_id'), String(chat.assistant_id));
    assert.equal(file.csv.includes(learner), named);
    assert(!file.csv.includes('@example.invalid'));
    if (!named) return;

    // Legacy fixtures can still report hidden transcripts. The download must disappear too.
    await dashboard.route('**/dashboard/info?**', async route => {
        const response = await route.fetch();
        await route.fulfill({response, json:{...await response.json(), chat_visibility_enabled:false}});
    });
    await dashboard.reload();
    await dashboard.getByText('Geometry tutor', {exact:true}).first().waitFor({timeout:10000});
    assert.equal(await csvLink.count(), 0);

    const creator = await browser.newContext({locale:'en-US', serviceWorkers:'block'});
    try {
        await creator.route('**/*', route => new URL(route.request().url()).origin === base.origin ?
            route.continue() : route.abort());
        const page = await creator.newPage();
        page.setDefaultTimeout(10000);
        await page.goto(base.href);
        await page.fill('#email', 'teacher@example.invalid');
        await page.fill('#password', process.env.NATIVE_FIXTURE_PASSWORD);
        await page.press('#password', 'Enter');
        await page.waitForFunction(() => !!localStorage.getItem('userToken'));
        await page.goto(new URL('/assistants?view=detail&id=' + chat.assistant_id, base).href);
        await page.getByRole('button', {name:'Activity', exact:true}).click();
        await page.getByRole('button', {name:/Click to expand/}).click();
        const refreshed = page.waitForResponse(r => new URL(r.url()).searchParams.get('search_content') === prompt);
        await page.locator('#content-search').fill(prompt);
        await refreshed;
        const result = await download(page, page.getByRole('button', {name:'Export CSV', exact:true}), prompt);
        assert.equal(result.query.get('search_content'), prompt);
        assert(!result.csv.includes('@example.invalid'));
        console.log('CSV downloads from the activity and Creator passed, including filters, BOM and visibility.');
    } finally {
        await creator.close();
    }
}
