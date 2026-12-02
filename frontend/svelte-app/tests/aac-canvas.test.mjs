import {test} from 'node:test';
import assert from 'node:assert/strict';
import {splitCanvasContent,canvasFromMessages} from '../src/lib/utils/aacCanvas.js';
const a=content=>({role:'assistant',content});
const canvas=(title,content)=>`<<<CANVAS title="${title}">>>${content}<<<END_CANVAS>>>`;
test('extract canvas, leave surrounding prose',()=>{const r=splitCanvasContent('Before '+canvas('Plan','**Hello**')+' after');assert.equal(r.text,'Before  after');assert.equal(r.events[0].content,'**Hello**');});
test('clear directive removes previous canvas in history',()=>{assert.equal(canvasFromMessages([a(canvas('Plan','x')),a('<<<CANVAS_CLEAR>>>')]),null);});
test('last canvas wins across and within messages',()=>{assert.equal(canvasFromMessages([a(canvas('Old','x')),a(canvas('New','y')+canvas('Last','z'))]).title,'Last');});
test('incomplete streamed canvas stays hidden and preserves previous',()=>{assert.equal(splitCanvasContent('text <<<CANVAS title="x">>>partial').text,'text');assert.equal(canvasFromMessages([a(canvas('Old','x')),a('<<<CANVAS')]).title,'Old');});
test('user directives cannot alter canvas',()=>{assert.equal(canvasFromMessages([{role:'user',content:canvas('Bad','x')}]),null);});
test('clear and replace in same message follows order',()=>{assert.equal(canvasFromMessages([a('<<<CANVAS_CLEAR>>>'+canvas('Next','n'))]).title,'Next');assert.equal(canvasFromMessages([a(canvas('Next','n')+'<<<CANVAS_CLEAR>>>')]),null);});
test('Qwen single-chevron opener still renders a completed guide',()=>{
 const result=splitCanvasContent('Guide <<<CANVAS title="Upload">\n![Step](/img/aac-tutorials/kb-ingest.png)\n<<<END_CANVAS>>> Next');
 assert.equal(result.text,'Guide  Next');assert.equal(result.events[0].title,'Upload');
 assert.match(result.events[0].content,/kb-ingest.png/);
});
test('a finished message closed with </CANVAS> keeps its canvas and its prose',()=>{
 // JAP GDE11, 2 December: the teacher saw only the first sentence and no canvas card.
 const r=splitCanvasContent('I found 3 assistants. <<<CANVAS title="Compare">>>| a | b |</CANVAS> Four limits follow.',true);
 assert.equal(r.text,'I found 3 assistants.  Four limits follow.');assert.equal(r.events[0].content,'| a | b |');
});
test('a finished message with a canvas never closed shows it in the panel',()=>{
 const r=splitCanvasContent('Intro <<<CANVAS title="T">>>table and bullets',true);
 assert.equal(r.text,'Intro');assert.equal(r.events[0].content,'table and bullets');
 assert.equal(canvasFromMessages([a('Intro <<<CANVAS title="T">>>table')]).title,'T');
});
test('the message still streaming keeps an open canvas hidden',()=>{
 assert.equal(canvasFromMessages([a(canvas('Old','x')),a('<<<CANVAS title="New">>>part')],true).title,'Old');
 assert.equal(splitCanvasContent('text <<<CANVAS title="x">>>partial').text,'text');
});
