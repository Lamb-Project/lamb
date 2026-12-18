// A canvas closes with <<<END_CANVAS>>>; models also write </CANVAS> or drop a chevron (JAP GDE11, 2 December).
const CLOSE = String.raw`(?:<{1,3}END_CANVAS>{1,3}|<\/CANVAS>)`;
const OPEN = String.raw`<<<CANVAS(?:\s+title="([^"]*)")?>{1,3}`;
const DIRECTIVES = new RegExp(`${OPEN}([\\s\\S]*?)${CLOSE}|<<<CANVAS_CLEAR>>>`, 'g');
const UNCLOSED = new RegExp(`${OPEN}([\\s\\S]*)$`);

/** Parse complete directives. While a message streams, unfinished canvas markup stays hidden;
 * once it is finished, a canvas left open runs to the end of the message, so nothing is lost. */
export function splitCanvasContent(text = '', finished = false) {
 const events = [];
 let clean = text.replace(DIRECTIVES, (all, title, content, offset) => {
  events.push(all === '<<<CANVAS_CLEAR>>>' ? null : {title: title || '', content: content.trim(), offset});
  return '';
 });
 const open = finished ? clean.match(UNCLOSED) : null;
 if (open && open[2].trim()) events.push({title: open[1] || '', content: open[2].trim(), offset: text.length - open[0].length});
 clean = clean.replace(/<<<CANVAS[\s\S]*$/, '').trim();
 return {text: clean, events};
}
/**
 * @param {{role: string, content: string}[]} messages
 * @returns {{title: string, content: string, offset: number, key: string} | null}
 */
export function canvasFromMessages(messages, streaming = false) {
 let canvas = null;
 messages.forEach((message, index) => {
  if (message.role !== 'assistant') return;
  const finished = !(streaming && index === messages.length - 1);
  for (const event of splitCanvasContent(message.content, finished).events) {
   canvas = event ? {...event, key: `${index}:${event.offset}:${event.content}`} : null;
  }
 });
 return canvas;
}
