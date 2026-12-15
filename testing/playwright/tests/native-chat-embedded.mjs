import assert from 'node:assert/strict';

/** A different site frames a real signed launch. The only synthetic page is the LMS shell. */
export async function checkEmbedded(browser, base, sign) {
    const engine = browser.browserType().name();
    for (const secure of [false, true]) {
        const tool = secure ? new URL(process.env.NATIVE_OIDC_BASE) : base;
        assert.equal(tool.hostname, '127.0.0.1');
        const host = tool.protocol + '//localhost:' + tool.port + '/status';
        const issuer = new URL(process.env.NATIVE_OIDC_ISSUER);
        assert.equal(issuer.hostname, '127.0.0.1');
        const ctx = await browser.newContext({ignoreHTTPSErrors:true, locale:'en-US', serviceWorkers:'block'});
        await ctx.route('**/*', route => {
            const url = new URL(route.request().url());
            if (url.href === host || url.origin === tool.origin || url.origin === issuer.origin) return route.continue();
            return route.abort();
        });
        const page = await ctx.newPage();
        ctx.setDefaultTimeout(10000);
        if (engine === 'chromium') {
            const session = await ctx.newCDPSession(page);
            await session.send('Network.enable');
            await session.send('Network.setCookieControls', {enableThirdPartyCookieRestriction:true});
        }
        const action = new URL('/lamb/v1/lti/launch', tool).href;
        const identity = 'Embedded reader ' + engine + (secure ? 'TLS' : 'HTTP');
        const paths = [];
        ctx.on('requestfailed', r => paths.push([new URL(r.url()).pathname, r.failure()?.errorText]));
        ctx.on('response', r => {
            const path = new URL(r.url()).pathname;
            if (path.includes('/lti/') || path.includes('/chat/') || path === '/authorize') paths.push([path,r.status()]);
        });
        const outcomes = [];
        try {
            for (const first of [true,false]) {
                const origin = await page.goto(host);
                assert.equal(origin.status(), 200);
                await page.setContent('<!doctype html><iframe width="1000" height="700" name="tool"></iframe>');
                await page.evaluate(({action,fields}) => {
                    const form = document.createElement('form');
                    form.method='POST'; form.action=action; form.target='tool';
                    for (const [name,value] of Object.entries(fields)) {
                        const field=document.createElement('input');
                        field.name=name; field.value=value; form.append(field);
                    }
                    document.body.append(form); form.submit();
                }, {action, fields:sign('named-seminar','Learner',identity,action)});
                const frame = page.frameLocator('iframe');
                if (first) {
                    await frame.getByText('Your teacher can read your conversations in this chat.').waitFor();
                    await frame.getByRole('button',{name:'Enter the chat'}).click();
                }
                let view = frame;
                await frame.locator('textarea:enabled, form[target="_blank"] button:visible').first().waitFor();
                const separate = await frame.getByRole('button',{name:'Open chat in a new tab'}).isVisible();
                if (engine === 'chromium') assert.equal(separate, !secure);
                outcomes.push(separate ? 'new tab' : 'embedded');
                if (separate) {
                    const tab = ctx.waitForEvent('page');
                    await frame.getByRole('button',{name:'Open chat in a new tab'}).click();
                    view = await tab;
                    await view.waitForURL('**/student?activity=*');
                    assert.deepEqual([...new URL(view.url()).searchParams.keys()], ['activity']);
                    assert.equal(await view.evaluate(() => window.opener), null);
                }
                await view.locator('textarea:enabled').waitFor();
                const cookies = await ctx.cookies();
                const cookie = cookies.find(c => c.name === 'lamb_activity_chat');
                assert(cookie && cookie.httpOnly && cookie.secure === secure);
                assert.equal(cookie.sameSite,secure ? 'None' : 'Lax');
                if (secure && engine === 'chromium') assert.equal(cookie.partitionKey, 'https://localhost');
                if (first) {
                    await view.locator('textarea').fill('Read this after reopening');
                    await view.getByRole('button',{name:'Send',exact:true}).click();
                    await view.getByRole('button',{name:'Copy',exact:true}).first().waitFor();
                } else {
                    await view.getByRole('button',{name:'Read this after reopening',exact:true}).click();
                    await view.getByRole('button',{name:'Copy',exact:true}).first().waitFor();
                }
                await view.getByRole('button',{name:'Exit',exact:true}).click();
                await view.locator('textarea').waitFor({state:'detached'});
                assert(!(await ctx.cookies()).some(c=>c.name === 'lamb_activity_chat'));
                if (separate) await view.close();
            }
            assert.deepEqual(paths.filter(([p])=>p.endsWith('/probe')).map(r=>r[1]), outcomes.map(mode => mode === 'new tab' ? 409 : 204));
            assert.equal(paths.filter(([p])=>p.endsWith('/enter')).length,1);
            console.log(engine, tool.protocol, outcomes.join(', '), 'verified notice, return, history and exit.');
            if (secure && engine === 'chromium') {
                const login = new URL('/lamb/v1/lti/login', tool);
                login.search = new URLSearchParams({iss:issuer.origin,login_hint:'Published Learner',
                    target_link_uri:action,client_id:'native-test-client'});
                await page.evaluate(href => { document.querySelector('iframe').src=href; }, login.href);
                const frame = page.frameLocator('iframe');
                await frame.getByRole('button',{name:'Published history',exact:true}).click();
                // The migrated thread is initially empty. A later LTI 1.1 journey adds its first answer.
                await frame.getByRole('button',{name:'Rename',exact:true}).waitFor();
                await frame.locator('textarea:enabled').waitFor();
                assert(paths.some(([path,code]) => path === '/authorize' && code === 200));
                console.log('Framed OIDC also reopens the existing publication history.');
            }
        } catch (problem) {
            console.error('Embedded launch path and status only', paths.slice(-14));
            throw problem;
        } finally { await ctx.close(); }
    }
}
