import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const fixtures = new URL('../../native-chat/', import.meta.url);
const sample = await readFile(new URL('markdown-sample.md', fixtures),'utf8');

export async function checkMarkdown(browser, base, launch) {
    for (const mobile of [false, true]) {
        const ctx = await browser.newContext({viewport: mobile ? {width:390,height:844} : {width:1280,height:840}});
        try {
            for (const [file, type] of [['parabola.png','image/png'],['parabola.webm','video/webm'],['parabola.mp4','video/mp4']]) {
                const body = await readFile(new URL('media/'+file, fixtures));
                await ctx.route(new URL('/img/markdown-fixture/'+file,base).href, route => route.fulfill({body,contentType:type}));
            }
            const page = await ctx.newPage();
            await launch(page,'named-seminar','Learner','Markdown '+(mobile?'phone':'desktop'));
            await page.getByLabel('Assistant',{exact:true}).selectOption({label:'Geometry tutor'});
            const message = page.getByRole('textbox',{name:'Message',exact:true});
            const wide = '\n\n| North | East | South | West | Center | Start | End | Count |\n|---|---|---|---|---|---|---|---|\n|1|2|3|4|5|6|7|8|';
            const extra = wide + '\n\n<video controls aria-label="HTML video"><source src="/img/markdown-fixture/parabola.mp4"><source src="/img/markdown-fixture/parabola.webm"></video>\n\n```mermaid\ninvalid diagram\n```';
            await message.fill(sample+extra);
            await message.press('Enter');
            // Observe the streamed assistant table before the copy control appears on completion.
            await page.locator('article').last().locator('table').first().waitFor();
            await page.getByRole('button',{name:'Copy',exact:true}).waitFor();
            const answer = page.locator('article').last();
            await answer.getByRole('img',{name:'Diagram',exact:true}).waitFor();
            await page.reload();
            if (mobile) await page.getByRole('button',{name:'History',exact:true}).click();
            await page.getByRole('button',{name:/^# A quadratic/}).click();
            await answer.getByRole('heading',{name:'A quadratic in three representations'}).waitFor();
            const rich = answer.locator('.message-body');
            const table = rich.locator('table').first();
            assert.equal(await table.locator('thead th').count(),2);
            assert.equal(await table.locator('tbody tr').count(),3);
            assert.equal(await table.locator('tbody tr:first-child td:last-child').innerText(),'4');
            if (mobile) assert(await rich.locator('table').last().evaluate(el => {
                el.scrollLeft = 100;
                return el.scrollWidth > el.clientWidth && el.scrollLeft > 0;
            }));
            assert.equal(await rich.locator('strong').innerText(),'square');
            assert.equal(await rich.locator('em').innerText(),'non-negative');
            assert.equal(await rich.locator('del').count(),1);
            assert.equal(await rich.locator('blockquote').count(),1);
            assert.equal(await rich.locator('hr').count(),1);
            assert.equal(await rich.locator('ol li ul li').count(),1);
            const tasks = rich.getByRole('checkbox');
            assert.equal(await tasks.count(),2);
            assert(await tasks.first().isChecked() && !(await tasks.last().isChecked()));
            assert(await tasks.first().isDisabled());
            assert((await rich.locator('pre > code.language-python').innerText()).includes('return x * x'));
            assert.equal(await rich.locator('p > code').innerText(),'square(-2)');
            assert.equal(await rich.getByRole('link',{name:'Open the graph image'}).getAttribute('href'),'/img/markdown-fixture/parabola.png');
            const graph = rich.getByRole('img',{name:'Parabola with a point on the right branch'});
            await graph.evaluate(async img => {await img.decode(); if(img.naturalWidth!==540) throw Error('Image did not decode');});
            for (const name of ['Watch the point move along the parabola','HTML video']) {
                const video = rich.locator('video[aria-label="'+name+'"]');
                await video.evaluate(async el=>{
                    el.muted=true;
                    await el.play();
                    await new Promise((resolve,reject)=>{
                        const deadline=setTimeout(()=>reject(Error('Video time did not advance')),5000);
                        el.addEventListener('timeupdate',()=>{clearTimeout(deadline);resolve();},{once:true});
                    });
                    if (el.getAttribute('aria-label')==='HTML video' && el.canPlayType('video/mp4; codecs="avc1.42E01E"') &&
                        !el.currentSrc.endsWith('.mp4')) throw Error('Supported MP4 source did not play');
                    if (!el.controls || el.videoWidth!==540 || el.currentTime<=0) throw Error('Video playback failed');
                    el.pause();
                });
            }
            const diagram = rich.getByRole('img',{name:'Diagram',exact:true});
            await diagram.evaluate(async img=>{await img.decode();if(img.naturalHeight<=0)throw Error('Missing diagram drawing');});
            await rich.getByText('Diagram source',{exact:true}).click();
            assert((await rich.locator('details[open] code').innerText()).includes('Multiply x by itself'));
            await rich.getByText('Couldn’t render this diagram.',{exact:true}).waitFor();
            // Two formulas in dollar form, then one block and one inline formula in backslash form.
            assert.equal(await rich.locator('.katex').count(),4);
            assert.equal(await rich.locator('.katex-display').count(),2);
            assert.equal(await rich.locator('p',{hasText:'Its discriminant is'}).locator('.katex').count(),1);
            assert(await rich.evaluate(el => {
                const prose = el.cloneNode(true);
                prose.querySelectorAll('.katex').forEach(formula => formula.remove());
                return !/\\[[\]()]/.test(prose.textContent);
            }));
            // Two prices in one sentence are text, not a formula.
            const prices = rich.getByText('The book costs $5 and the pen costs $10.',{exact:true});
            assert.equal(await prices.count(),1);
            assert.equal(await prices.locator('.katex').count(),0);
            assert(await rich.locator('.sqrt svg path').first().evaluate(path=>path.getBoundingClientRect().height>0));
            assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
            console.log((mobile?'Phone':'Desktop')+' Markdown: headings, emphasis, links, lists, tasks, quote, rule, code, table, image decode, two video players, Mermaid and math verified after reload.');
        } finally { await ctx.close(); }
    }
}
