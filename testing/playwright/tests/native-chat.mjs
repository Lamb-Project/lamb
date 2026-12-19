import assert from 'node:assert/strict';
import { checkEmbedded } from './native-chat-embedded.mjs';
import { checkMarkdown } from './native-chat-markdown.mjs';
import { checkStudentFiles } from './native-chat-uploads.mjs';
import { checkChatDownloads } from './chat-csv.mjs';
import { createHmac, randomUUID } from 'node:crypto';
import { chromium, request as apiRequest } from 'playwright';

const base = new URL(process.env.NATIVE_FIXTURE_URL || 'http://127.0.0.1:19864');
assert(['localhost','127.0.0.1'].includes(base.hostname));
const secret = process.env.NATIVE_FIXTURE_SECRET;
assert(secret, 'Set the secret for the disposable LTI fixture');
const encode = value => encodeURIComponent(value).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());
const launchUrl = new URL('/lamb/v1/lti/launch',base).href;
function sign(resource, role, subject, url=launchUrl, consumer='native-chat-fixture', locale='') {
    const fields = {
        oauth_consumer_key:consumer, oauth_nonce:randomUUID(),
        oauth_signature_method:'HMAC-SHA1', oauth_timestamp:String(Math.floor(Date.now()/1000)),oauth_version:'1.0',
        ...(locale ? {launch_presentation_locale: locale} : {}),
        resource_link_id:resource, roles:role, user_id:subject,lis_person_name_full:subject,
        lis_person_contact_email_primary:subject.toLowerCase().replaceAll(' ','-')+'@example.invalid',
        lti_message_type:'basic-lti-launch-request',lti_version:'LTI-1p0',
        tool_consumer_instance_guid:'local-fixture',context_id:'synthetic-course'
    };
    const parameters = Object.keys(fields).sort().map(key => encode(key)+'='+encode(fields[key])).join('&');
    const signature = ['POST',url,parameters].map(encode).join('&');
    return {...fields, oauth_signature:createHmac('sha1',encode(secret)+'&').update(signature).digest('base64')};
}
async function launch(page, resource, role, subject, locale='') {
    await page.goto(base.href);
    await page.evaluate(({action,fields}) => {
        const form=document.createElement('form');
        form.method='POST'; form.action=action;
        for (const [name,value] of Object.entries(fields)) {
            const field=document.createElement('input');field.type='hidden';field.name=name;field.value=value;form.append(field);
        }
        document.body.append(form); form.submit();
    },{action:launchUrl,fields:sign(resource,role,subject,launchUrl,undefined,locale)});
    if(role==='Learner'){
        await page.waitForURL(url=>url.pathname.endsWith('/student') || url.pathname.endsWith('/launch'));
        if(!page.url().includes('/student')) {
            const accept=page.locator('#enter-chat');
            if (locale) {
                await accept.waitFor();
                const lang=locale.split(/[-_]/)[0];
                assert.equal(await page.locator('html').getAttribute('lang'),lang);
                assert.equal(await accept.textContent(),{
                    ca:'Entra al xat', es:'Entrar en el chat', eu:'Sartu txatean', en:'Enter the chat'
                }[lang]);
            }
            await accept.click();
        }
        await page.waitForURL('**/student?activity=*');
    } else await page.waitForURL('**/dashboard?**');
}
const browser=await chromium.launch({channel:process.env.CHROME_CHANNEL || 'chrome',headless:true});
try {
    await checkEmbedded(browser, base, sign);
    await checkStudentFiles(browser, base, launch);
    for(const [resource,named,mobile] of [['named-seminar',true,false],['anonymous-seminar',false,true]]) {
        const ctx=await browser.newContext({viewport:mobile?{width:390,height:844}:{width:1024,height:768}});
        // Keep these launch credentials confined to the synthetic installation.
        await ctx.route('**/*',r=>new URL(r.request().url()).origin===base.origin?r.continue():r.abort());
        const page=await ctx.newPage();
        page.setDefaultTimeout(10000);
        page.on('pageerror', e => console.error('Browser error:',e.message));
        const learner=named?'River Student':'Grove Student';
        await launch(page,resource,'Learner',learner);
        const api='/lamb/v1/modules/chat/student/'+new URL(page.url()).searchParams.get('activity');
        const prompt=resource+' exercise '+randomUUID().slice(0,8);
        const message=page.getByRole('textbox',{name:'Message',exact:true});
        await page.getByLabel('Assistant',{exact:true}).selectOption({label:'Geometry tutor'});
        await message.fill(prompt);
        await message.press('Enter');
        await page.getByRole('button',{name:'Copy',exact:true}).waitFor();
        assert((await page.locator('article').last().innerText()).includes(prompt));
        await page.getByRole('button',{name:'Rename',exact:true}).click();
        await page.getByRole('textbox',{name:'Conversation title'}).fill(prompt+' saved');
        await page.getByRole('button',{name:'Save',exact:true}).click();
        await page.getByText(prompt+' saved',{exact:true}).last().waitFor();
        await page.getByRole('button',{name:'Archive chat'}).click();
        await page.getByRole('button',{name:'Restore',exact:true}).waitFor();
        let {chats} = await (await ctx.request.get(new URL(api+'/history',base).href)).json();
        const chat=chats.find(c=>c.title===prompt+' saved');
        assert.equal(chat.archived,1);
        assert.equal((await ctx.request.delete(new URL(api+'/chats/'+chat.id,base).href)).status(),405);
        await page.reload();
        if(mobile) await page.getByRole('button',{name:'History',exact:true}).click();
        await page.getByRole('button',{name:'Archive',exact:true}).click();
        await page.getByRole('button',{name:chat.title,exact:true}).click();
        assert.equal(await message.isDisabled(),true);
        const peer=await browser.newContext();
        const other=await peer.newPage();
        await launch(other,resource,'Learner','Second Student');
        assert.equal((await peer.request.get(new URL(api+'/chats/'+chat.id,base).href)).status(),404);
        await peer.close();
        const teacher=await browser.newContext();
        const monitor=await teacher.newPage();
        await launch(monitor,resource,'Instructor','Synthetic Teacher');
        const row=monitor.getByRole('button').filter({hasText:chat.title});
        await row.waitFor(); assert.equal((await row.innerText()).includes(learner),named);
        await row.click();
        await monitor.getByText(prompt,{exact:true}).first().waitFor();
        await checkChatDownloads(browser, base, monitor, chat, prompt, learner, named);
        await teacher.close(); await ctx.close();
        console.log(resource+' verified launch, student work, archive, peer isolation and teacher transcript');
    }
    for (const [locale, newChat, message, send] of [
        ['en','New chat','Message','Send'], ['ca','Xat nou','Missatge','Envia'],
        ['es','Nuevo chat','Mensaje','Enviar'], ['eu','Txat berria','Mezua','Bidali']
    ]) {
        const ctx = await browser.newContext({locale:locale === 'en' ? 'es-ES' : 'en-US'});
        const page = await ctx.newPage();
        const language = { en:'en-US', es:'es_MX', ca:'ca-ES', eu:'eu_ES' }[locale];
        await launch(page, 'named-seminar', 'Learner', 'Language fixture ' + locale, language);
        assert.equal(new URL(page.url()).searchParams.get('lang'), locale);
        console.log('The launch, disclosure and chat used', locale, 'without a saved preference.');
        const compose = page.getByRole('textbox', {name:message, exact:true});
        await page.getByRole('button', {name:newChat, exact:true}).waitFor();
        await compose.waitFor();
        assert.equal(await page.locator('html').getAttribute('lang'), locale);
        await compose.focus();
        // A pasted message must not silently lose its tail. One emoji is one
        // character at the server, even though a textarea uses two UTF-16 units.
        const limit = 'x'.repeat(15999) + '📐';
        await page.keyboard.insertText(limit + 'Z');
        assert((await compose.inputValue()) === limit + 'Z', 'Long paste was truncated');
        const warning = page.locator('#message-limit[role=alert]');
        await warning.waitFor();
        assert.match(await warning.innerText(), /16\D?000/);
        assert.equal(await compose.getAttribute('aria-describedby'), 'message-limit');
        assert(await page.getByRole('button', {name:send, exact:true}).isDisabled());
        await compose.press('Enter');
        assert((await compose.inputValue()) === limit + 'Z');
        await compose.press('Backspace');
        assert((await compose.inputValue()) === limit);
        await warning.waitFor({state:'hidden'});
        assert(await page.getByRole('button', {name:send, exact:true}).isEnabled());
        await compose.fill('');
        await compose.pressSequentially('One');
        await compose.press('Shift+Enter');
        await compose.pressSequentially('Two');
        assert.equal(await compose.inputValue(), 'One\nTwo');
        await compose.press('Tab');
        assert(await page.getByRole('button', {name:send, exact:true}).evaluate(button => document.activeElement === button));
        await launch(page, 'changed-tutors', 'Learner', 'History reader', language);
        await page.getByRole('button', {name:'Past conversation', exact:true}).click();
        await page.getByText('My earlier work', {exact:true}).waitFor();
        await page.getByRole('status').filter({hasText:{
            en:'no longer available', ca:'ja no està disponible', es:'ya no está disponible', eu:'ez dago eskuragarri'
        }[locale]}).waitFor();
        assert(await compose.isDisabled());
        assert(await page.locator('.composer .send').isDisabled());
        assert(await page.locator('.composer .attach').isDisabled());
        await page.getByRole('button', {name:newChat, exact:true}).click();
        assert(await compose.isEnabled());
        await ctx.close();
    }
    console.log('English, Catalan, Spanish and Basque composer labels, keyboard navigation, multiline entry and read-only history verified.');
    await checkMarkdown(browser,base,launch);
    const returning=await browser.newContext();
    const page=await returning.newPage();
    await launch(page,'previous-term','Learner','Returning Student');
    await page.getByRole('button',{name:'Last term',exact:true}).click();
    await page.getByText('Retained branch',{exact:true}).waitFor();
    assert.equal(await page.getByText('Other branch',{exact:true}).count(),0);
    const attachment=await page.getByRole('link',{name:'lesson.txt'}).getAttribute('href');
    assert.equal(await (await returning.request.get(new URL(attachment,base).href)).text(),'Last term worksheet\n');
    const text=page.getByRole('textbox',{name:'Message',exact:true});
    await text.fill('Continue from last term'); await text.press('Enter');
    await page.locator('article').filter({has:page.getByRole('button',{name:'Copy',exact:true})})
        .filter({hasText:'Continue from last term'}).waitFor();
    const continuation=await page.locator('article').last().innerText();
    assert(continuation.includes('Retained teaching instructions') && continuation.includes('Retained branch') && !continuation.includes('Other branch'));
    await returning.close();
    console.log('Populated upgrade verified original link, selected branch, attachment and continued conversation.');
    const legacy=await browser.newContext();
    const legacyPage=await legacy.newPage();
    const pubUrl=new URL('/lamb/v1/lti_users/lti',base).href;
    const pub=await legacy.request.post(pubUrl,{maxRedirects:0,form:sign('single-link','Learner','Published Learner',pubUrl,'legacy-publication')});
    assert.equal(pub.status(),303);
    await legacyPage.goto(pub.headers().location);
    await legacyPage.getByRole('button',{name:'Published history',exact:true}).click();
    await legacyPage.getByRole('button',{name:'Rename',exact:true}).waitFor();
    const pending='Practice this sentence '.repeat(60).trim();
    const composer=legacyPage.getByRole('textbox',{name:'Message',exact:true});
    await composer.fill(pending); await composer.press('Enter');
    // Stop after at least one visible chunk. The no-output case is exercised separately.
    await legacyPage.locator('article:not(.mine) .message-body').filter({hasText:/\S/}).waitFor();
    await legacyPage.getByRole('button',{name:'Stop',exact:true}).click();
    // The question is on record from the moment it arrived, and what came of the answer is kept,
    // marked as stopped (access design of 13 December 2026: one store, way A).
    await legacyPage.getByText('This answer was stopped before it ended.').waitFor();
    assert.equal(await composer.inputValue(),'');
    assert.equal(await legacyPage.locator('article').count(),2);
    assert.equal(await legacyPage.locator('article.mine').first().innerText().then(t=>t.includes(pending.slice(0,40))),true);
    await composer.fill('Retry a shorter question'); await composer.press('Enter');
    await legacyPage.getByRole('button',{name:'Copy',exact:true}).nth(1).waitFor();
    assert.equal(await legacyPage.locator('article').count(),4);
    // A file waits under the composer, goes with the next message to the assistant and stays under that
    // message (access design of 13 December 2026, decisions 19, 26 and 33).
    const [chooser]=await Promise.all([
        legacyPage.waitForEvent('filechooser'),
        legacyPage.getByRole('button',{name:'Attach a file or a picture',exact:true}).click()
    ]);
    const waiting=legacyPage.getByRole('list',{name:'Files to send with your next message'});
    const submit=legacyPage.getByRole('button',{name:'Send',exact:true});
    const turns=[];
    legacyPage.on('request',r=>{ if(r.url().endsWith('/turn')) turns.push(r.postDataJSON()); });
    // The file name can appear while history is still refreshing. Reproduce
    // that interval and check the draft survives an early Enter.
    let release;
    const history=new Promise(resolve=>{ release=resolve; });
    await legacyPage.route('**/history',async route=>{
        await history;
        await route.continue();
    },{times:1});
    try {
        await chooser.setFiles({name:'notes.txt',mimeType:'text/plain',buffer:Buffer.from('Photosynthesis needs light.\n')});
        await waiting.getByText('notes.txt',{exact:true}).waitFor();
        await composer.fill('What do my notes say?');
        assert(await submit.isDisabled());
        await composer.press('Enter');
        assert.equal(await composer.inputValue(),'What do my notes say?');
        assert.equal(turns.length,0);
    } finally { release(); }
    await submit.click();
    await legacyPage.getByRole('button',{name:'Copy',exact:true}).nth(2).waitFor();
    assert.equal(turns.length,1);
    assert.equal(turns[0].attachments.length,1);
    assert.equal(await waiting.count(),0);
    assert.equal(await legacyPage.locator('article.mine').last().getByRole('link',{name:'notes.txt'}).count(),1);
    assert((await legacyPage.locator('article').last().innerText()).includes('Photosynthesis needs light.'));
    console.log('A text file attached in the student chat reached the assistant and stays under its message.');
    await legacy.close();
    const tlsBase = new URL(process.env.NATIVE_OIDC_BASE);
    const issuer = new URL(process.env.NATIVE_OIDC_ISSUER);
    assert.equal(tlsBase.hostname, '127.0.0.1');
    assert.equal(issuer.hostname, '127.0.0.1');
    const oidc = await browser.newContext({ignoreHTTPSErrors:true});
    await oidc.route('**/*', route => [tlsBase.origin,issuer.origin].includes(new URL(route.request().url()).origin)
        ? route.continue() : route.abort());
    const oidcPage = await oidc.newPage();
    const initiate = new URL('/lamb/v1/lti/login', tlsBase);
    initiate.search = new URLSearchParams({iss:issuer.origin,login_hint:'Published Learner',
        target_link_uri:new URL('/lamb/v1/lti/launch',tlsBase).href,client_id:'native-test-client'});
    const authorized = oidcPage.waitForResponse(res => new URL(res.url()).origin === issuer.origin
        && new URL(res.url()).pathname === '/authorize' && res.status() === 200);
    await oidcPage.goto(initiate.href);
    await authorized;
    await oidcPage.waitForURL('**/student?activity=*');
    assert.equal(new URL(oidcPage.url()).searchParams.get('activity'), new URL(pub.headers().location,base).searchParams.get('activity'));
    await oidcPage.getByRole('button',{name:'Published history',exact:true}).click();
    await oidcPage.getByText('Retry a shorter question',{exact:true}).first().waitFor();
    await oidc.close();
    console.log('Signed LTI 1.3 OIDC round trip reopened the same migrated conversation and LTI 1.1 follow-up.');
    const direct=await browser.newContext();
    const login=await direct.request.post(new URL('/creator/login',base).href,{form:{email:'direct@example.invalid',password:process.env.NATIVE_FIXTURE_PASSWORD}});
    const signed=await login.json();
    assert(signed.success && signed.data.launch_url.startsWith('/m/chat/student?activity='));
    const directPage=await direct.newPage();
    await directPage.goto(new URL(signed.data.launch_url,base).href);
    const picker=directPage.getByLabel('Assistant',{exact:true});
    await picker.waitFor(); assert.deepEqual(await picker.locator('option').allTextContents(),['Algebra tutor']);
    const formula = String.raw`$$x = \frac{-b \pm \sqrt{b^2 - 4ac}}{2a}$$`;
    const mathComposer = directPage.getByRole('textbox',{name:'Message',exact:true});
    await mathComposer.fill(formula);
    await mathComposer.press('Enter');
    await directPage.getByRole('button',{name:'Copy',exact:true}).waitFor();
    await directPage.reload();
    await directPage.getByRole('button',{name:formula.slice(0,40),exact:false}).first().click();
    const radical = directPage.locator('article').first().locator('.katex-html .sqrt svg path').first();
    await radical.waitFor({state:'attached'});
    assert(await radical.evaluate(path => path.getAttribute('d')?.length > 20 &&
        path.ownerSVGElement.viewBox.baseVal.width > 0 && path.getBoundingClientRect().height > 0));
    assert.equal(await directPage.locator('article').first().locator('.katex-mathml math mfrac msqrt').count(),1);
    await direct.close();
    console.log('Legacy single-assistant publication and direct user assignment verified.');
    const count=24;
    const started=Date.now();
    const participants=await Promise.all(Array.from({length:count},async (_,i)=>{
        const client=await apiRequest.newContext({baseURL:base.href});
        try {
            const response=await client.post(launchUrl,{form:sign('class-load','Learner','class-member-'+i),maxRedirects:0});
            assert.equal(response.status(),303);
            const activity=new URL(response.headers().location,base).searchParams.get('activity');
            const path='/lamb/v1/modules/chat/student/'+activity;
            const history=await (await client.get(path+'/history')).json();
            assert.equal(history.chats.length,0);
            const headers={'X-Lamb-Chat':'1'};
            const created=await client.post(path+'/chats',{headers,data:{assistant_id:history.assistants[0].id}});
            const {id}=await created.json();
            const endpoint=path+'/chats/'+id;
            const content='Classroom question '+i;
            const send=()=>client.post(endpoint+'/turn',{headers,data:{content,request_id:key,revision:0}});
            const key=randomUUID();
            if(i===0) {
                const duplicate=await Promise.all([send(),send()]);
                assert.deepEqual(duplicate.map(r=>r.status()).sort(),[200,409]);
            } else assert.equal((await send()).status(),200);
            const saved=await (await client.get(endpoint)).json();
            // The question is stored as it arrives (revision 1), the answer as it ends (revision 2).
            assert.equal(saved.revision,2); assert.equal(saved.messages.length,2);
            assert.equal(saved.messages[0].content,content); assert(saved.messages[1].content.includes(content));
            return id;
        } finally {await client.dispose();}
    }));
    assert.equal(new Set(participants).size,count);
    console.log(count+' concurrent signed learners verified separate, persisted turns in '+(Date.now()-started)+' ms; duplicate turn committed once.');
} finally { await browser.close(); }
