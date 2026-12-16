// Display the result as an image. Diagram links and scripts have no interaction with the chat.
let library;
function loadMermaid() {
	library ??= import('mermaid').then(({ default: mermaid }) => {
		mermaid.initialize({
			startOnLoad: false, securityLevel: 'strict', htmlLabels: false,
			suppressErrorRendering: true, maxTextSize: 16000, maxEdges: 200,
			theme: 'base', fontFamily: 'Arial, sans-serif',
			themeVariables: {
				primaryColor: '#edf2fb', primaryTextColor: '#243751', primaryBorderColor: '#8094b4',
				lineColor: '#647991', secondaryColor: '#eaf3f1', tertiaryColor: '#fff7ed',
				edgeLabelBackground: '#ffffff'
			},
			flowchart: { htmlLabels: false, useMaxWidth: false }
		});
		return mermaid;
	}).catch(error => { library = undefined; throw error; });
	return library;
}

/**
 * @param {HTMLElement} root
 * @param {{diagram:string,source:string,error:string}} labels
 * @param {() => boolean} current
 */
export async function showDiagrams(root, labels, current) {
	for (const code of root.querySelectorAll('pre > code.language-mermaid')) {
		const pre = code.parentElement;
		if (!pre) continue;
		const source = (code.textContent || '').trim();
		const figure = document.createElement('figure');
		figure.className = 'chat-diagram';
		try {
			// Configuration belongs to the application. Keep unsupported input visible as source.
			if (source.startsWith('---') || source.includes('%%{') || source.length > 16000) throw Error();
			const mermaid = await loadMermaid();
			if (!current() || !root.contains(pre)) return;
			const { svg } = await mermaid.render('lamb-' + crypto.randomUUID(), source);
			if (!current() || !root.contains(pre)) return;
			const xml = new DOMParser().parseFromString(svg, 'image/svg+xml');
			const img = document.createElement('img');
			img.alt = xml.querySelector('title')?.textContent || labels.diagram;
			const box = xml.documentElement.getAttribute('viewBox')?.split(/\s+/).map(Number);
			if (box?.length === 4 && box[2] > 0 && box[3] > 0) {
				img.width = Math.ceil(box[2]); img.height = Math.ceil(box[3]);
			}
			img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
			const details = document.createElement('details');
			const summary = document.createElement('summary');
			summary.textContent = labels.source;
			pre.replaceWith(figure);
			details.append(summary, pre);
			figure.append(img, details);
		} catch {
			if (!current() || !root.contains(pre)) return;
			const caption = document.createElement('figcaption');
			caption.textContent = labels.error;
			pre.replaceWith(figure);
			figure.append(caption, pre);
		}
	}
}
