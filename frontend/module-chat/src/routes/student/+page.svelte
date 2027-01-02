<script>
	import { onMount, tick } from 'svelte';
	import { _, locale, initI18n, waitLocale } from '$lib/i18n.js';
	import { activityClient, messageLimit, messageTooLong, turnId } from '$lib/studentChat.js';
	import { documentLinks, withFigures } from '@lamb/chat-markdown';
	import { savedAnswer } from '$lib/savedAnswer.js';
	import ChatMarkdown from '$lib/ChatMarkdown.svelte';
	import { EditOutline, PlusOutline, ArchiveOutline, UndoOutline, OpenSidebarOutline, CloseOutline,
		MessageDotsOutline, FileCopyOutline, ArrowUpOutline, StopSolid, PaperClipOutline } from 'flowbite-svelte-icons';
	import '@fontsource-variable/dm-sans/wght.css';
	import './student.css';

	let ready = $state(false), busy = $state(false), sidebar = $state(false), archived = $state(false);
	/** @typedef {{id:string,message_id:string,filename:string,mime:string,truncated?:boolean}} ChatFile */
	/** @typedef {{id:string,role:string,content:string,interrupted?:boolean,figures?:{code:string,source:string}[],documents?:{code:string,source:string}[]}} Message */
	/** @typedef {{id:string,assistant_id:number,title:string,archived:boolean,read_only?:boolean}} Summary */
	/** @typedef {Summary & {revision:number,answer_pending?:boolean,attachments:ChatFile[],messages:Message[]}} Chat */
	/** @type {{id:number,name:string}[]} */
	let assistants = $state([]);
	/** @type {Summary[]} */
	let chats = $state([]);
	let chat = $state(/** @type {Chat | null} */ (null));
	let assistant = $state(0);
	let historyUnavailable = $state(false);
	/** @typedef {{id:string,requestId:string,revision:number,uncertain:boolean,acknowledged:boolean,error:string,notice:string}} Reading */
	let reading = $state(/** @type {Reading | null} */ (null));
	const waiting = $derived(!!reading || !!chat?.answer_pending);
	let draft = $state(''), question = $state(''), reply = $state(''), editing = $state(false), title = $state('');
	let error = $state(''), notice = $state(''), dashboard = $state(false), left = $state(false);
	/** @type {AbortController | null} */
	let controller = $state(null);
	/** @type {{enabled:boolean,limit_bytes:number,pictures:number[],assistant_limits?:Record<string,number>,conversation_limit_bytes?:number,text_limit?:number}} */
	let uploads = $state({enabled:false, limit_bytes:0, pictures:[]});
	/** @type {{assistant:number,requestId:string,id?:string}|null} */
	let opening = null;
	/** @typedef {{chat:string,requestId:string,revision:number}} UploadReceipt */
	let uncertainFile = $state(/** @type {UploadReceipt|null} */ (null));
	let uploading = $state(false), removing = $state(false), failedFile = $state('');
	let unconfirmedRemoval = $state('');
	const locked = $derived(busy || uploading || removing || !!uncertainFile);
	/** @type {HTMLInputElement | undefined} */
	let picker = $state();
	/** @type {string[] | undefined} */
	let sites = $state(undefined);
	/** @type {ReturnType<typeof activityClient> | undefined} */
	let api = $state();
	function client() {
		if (!api) throw new Error('invalidActivity');
		return api;
	}
	/** @type {HTMLElement | undefined} */
	let thread = $state();
	/** @type {HTMLTextAreaElement | undefined} */
	let composer = $state();
	/** @type {HTMLButtonElement | undefined} */
	let historyButton = $state();
	/** @type {HTMLButtonElement | undefined} */
	let closeHistoryButton = $state();
	$effect(() => { if ($locale) document.documentElement.lang = $locale; });
	/** @param {string} key */
	const t = (key) => $_('studentChat.' + key);
	const visibleChats = $derived(chats.filter(c => Boolean(c.archived) === archived));
	const assistantName = $derived(assistants.find(a => a.id === (chat?.assistant_id ?? assistant))?.name || '');
	const pending = $derived((chat?.attachments || []).filter(f => !f.message_id));
	const tooLong = $derived(messageTooLong(draft));
	const canSend = $derived(!waiting && !tooLong && !locked && !failedFile && !unconfirmedRemoval && (!pending.length || uploads.enabled) && !chat?.archived && !chat?.read_only && assistants.some(a => a.id === (chat?.assistant_id ?? assistant)) && !!draft.trim());
	const knownErrors = ['invalidActivity','expired','unavailable','conflict','rate','failed','interrupted',
		'uploadsOff','tooLarge','fileType','noPictures','imageRejected','requestTooLong','imageUnavailable','noText','readerBusy','tooManyFiles','conversationFull'];
	const selectedLimit = $derived(uploads.assistant_limits?.[String(chat?.assistant_id ?? assistant)] ?? uploads.limit_bytes);
	const readsPictures = $derived(uploads.pictures.includes(chat?.assistant_id ?? assistant));
	const documents = $derived((chat?.messages || []).flatMap(message => message.documents || []));
	const citations = {
		/** @param {string} code */
		read: async (code) => {
			if (!chat || !documents.some(item => item.code === code)) throw new Error('unavailable');
			return client().document(chat.id, code);
		},
		unavailable: () => { error = 'documentUnavailable'; }
	};
	const figures = $derived((chat?.messages || []).flatMap(message => message.figures || []));
	/** @param {Message} message */
	function readable(message) {
		if (typeof message.content !== 'string') return '';
		return message.role === 'assistant' ? withFigures(message.content, figures, code => client().figure(chat?.id || '', code), documents) : message.content;
	}
	/** @param {string} id */
	const shownWith = (id) => (chat?.attachments || []).filter(f => f.message_id === id);
	const elsewhere = $derived((chat?.attachments || []).filter(f => f.message_id && !(chat?.messages || []).some(m => m.id === f.message_id)));
	/** @param {unknown} e */
	function report(e) { error = e instanceof Error && knownErrors.includes(e.message) ? e.message : 'failed'; }
	async function refresh() {
		const data = await client().json('/history');
		assistants = data.assistants;
		chats = data.chats;
		dashboard = Boolean(data.dashboard);
		uploads = data.uploads || {enabled:false, limit_bytes:0, pictures:[]};
		sites = Array.isArray(data.sites) ? data.sites : undefined;
		if (!assistants.some(a => a.id === assistant)) assistant = assistants[0]?.id ?? 0;
	}
	async function start() {
		busy = true; error = '';
		try {
			api = activityClient(new URL(location.href).searchParams.get('activity'));
			await refresh();
			historyUnavailable = false;
		} catch (e) {
			historyUnavailable = true;
			report(e);
		} finally { busy = false; }
	}
	onMount(() => {
		let live = true;
		const desktop = matchMedia('(min-width:701px)');
		const resetDrawer = () => { if (desktop.matches) sidebar = false; };
		desktop.addEventListener('change', resetDrawer);
		(async () => {
			initI18n(); await waitLocale();
			await start();
			if (live) ready = true;
		})();
		return () => { live = false; desktop.removeEventListener('change', resetDrawer); controller?.abort(); };
	});
	async function toggleHistory() {
		sidebar = !sidebar;
		await tick();
		if (sidebar) closeHistoryButton?.focus();
		else historyButton?.focus();
	}
	async function reset() {
		if (locked) return;
		opening = null; failedFile = ''; unconfirmedRemoval = '';
		reading = null; question = ''; reply = '';
		chat = null; draft = ''; editing = false; sidebar = false; archived = false; error = ''; notice = '';
		await tick(); composer?.focus();
	}
	/** @param {string} id */
	async function open(id) {
		if (locked) return;
		busy = true; error = ''; notice = '';
		try {
			chat = await client().json('/chats/' + id);
			opening = null; failedFile = ''; unconfirmedRemoval = '';
			reading = null; question = ''; reply = ''; editing = false; sidebar = false; draft = '';
			await tick(); thread?.scrollTo(0, thread.scrollHeight);
		} catch(e) { report(e); } finally { busy = false; }
	}
	/** @param {{archived?:boolean,title?:string}} changes */
	async function update(changes) {
		if (!chat || locked || unconfirmedRemoval) return;
		busy = true; error = '';
		try {
			await client().json('/chats/' + chat.id, 'PATCH', changes);
			chat = await client().json('/chats/' + chat.id); editing = false;
			await refresh();
			if (changes.archived !== undefined) { archived = changes.archived; notice = archived ? 'archived' : 'restored'; }
		} catch(e) { report(e); } finally { busy = false; }
	}
	async function ensureChat() {
		if (!chat) {
			// A retry after a lost reply must reopen this conversation even when
			// the first read failed. An explicit New chat starts another request.
			if (!opening || opening.assistant !== assistant) opening = {assistant, requestId: turnId()};
			if (!opening.id) {
				const created = await client().json('/chats', 'POST', { assistant_id: assistant, request_id: opening.requestId });
				opening.id = created.id;
			}
			chat = await client().json('/chats/' + opening.id);
			opening = null;
		}
		if (!chat) throw new Error('unavailable');
		return chat;
	}
	async function checkAnswer() {
		const turn = reading;
		if (!turn) return;
		busy = true; error = ''; notice = 'checking';
		try {
			const result = await savedAnswer(() => client().json('/chats/' + turn.id), turn);
			if (!result || (result.result === 'missing' && turn.acknowledged)) {
				notice = 'checkLater';
				return;
			}
			// Swap the preview for the saved transcript in the same render.
			// Never offer a saved question as a draft for a second send.
			chat = result.saved;
			const missing = result.result === 'missing';
			draft = missing ? question : '';
			error = missing ? turn.error : result.result === 'unanswered' ? 'unanswered' : '';
			notice = missing ? turn.notice : '';
			question = ''; reply = ''; reading = null;
			await refresh();
		} catch(e) {
			notice = reading ? 'checkLater' : '';
			report(e);
		} finally { busy = false; }
	}
	async function send() {
		if (!canSend) return;
		let requestId;
		try { requestId = turnId(); }
		catch (e) { report(e); return; }
		const request = new AbortController();
		const attachments = pending.map(file => file.id);
		busy = true; error = ''; notice = ''; question = draft.trim(); reply = ''; draft = '';
		controller = request;
		let acknowledged = false;
		let attempted = false;
		let uncertain = false;
		try {
			const target = await ensureChat();
			attempted = true;
			await client().turn(target.id, {content: question, revision: target.revision, request_id: requestId, attachments},
				request.signal, (chunk) => {
					const follow = thread && thread.scrollHeight - thread.scrollTop - thread.clientHeight < 120;
					reply += chunk;
					if (follow) tick().then(() => thread?.scrollTo(0,thread.scrollHeight));
				});
			acknowledged = true;
		} catch(e) {
			uncertain = request.signal.aborted || e instanceof TypeError ||
				(e instanceof Error && ['interrupted','TimeoutError'].includes(e.message));
			if (request.signal.aborted) notice = 'stopped'; else report(e);
		} finally {
			controller = null;
			if (attempted && chat) {
				reading = { id: chat.id, requestId, revision: chat.revision, uncertain, acknowledged, error, notice };
				await checkAnswer();
			} else {
				draft = question; question = ''; reply = ''; busy = false;
			}
			await tick(); composer?.focus();
		}
	}
	/** @param {Event & {currentTarget:HTMLInputElement}} event */
	async function attach(event) {
		const file = event.currentTarget.files?.[0];
		event.currentTarget.value = '';
		if (!file || locked || failedFile || unconfirmedRemoval || chat?.read_only) return;
		error = ''; notice = '';
		uploading = true;
		let accepted = false;
		/** @type {UploadReceipt|null} */
		let receipt = null;
		try {
			if (file.size > selectedLimit) throw new Error('tooLarge');
			const target = await ensureChat();
			receipt = {chat: target.id, requestId: turnId(), revision: target.revision};
			const added = await client().upload(target.id, file, receipt);
			if (chat?.id !== target.id) return;
			accepted = true;
			chat.attachments = [...chat.attachments, added];
			await refresh();
		} catch(e) {
			if (!accepted) {
				failedFile = file.name;
				const status = e instanceof Error && 'status' in e && typeof e.status === 'number' ? e.status : 0;
				// A definite refusal saved nothing. For a lost receipt we must
				// confirm removal before offering another message with files.
				if (receipt && (status < 400 || status >= 500)) uncertainFile = receipt;
			}
			if (uncertainFile) error = 'uploadUnconfirmed';
			else report(e);
		} finally { uploading = false; await tick(); composer?.focus(); }
	}
	async function discardFile() {
		if (busy || uploading || removing) return;
		error = '';
		const receipt = uncertainFile;
		if (receipt) {
			removing = true;
			try {
				try { await client().discard(receipt); }
				catch (e) {
					if (!(e instanceof Error && e.message === 'alreadySent')) throw e;
					error = 'conflict';
				}
				// An interrupted read leaves the same idempotent discard available.
				chat = await client().json('/chats/' + receipt.chat);
				uncertainFile = null;
			} catch (e) {
				report(e);
				if (error === 'failed') error = 'removalUnconfirmed';
				return;
			} finally { removing = false; }
		}
		failedFile = '';
		composer?.focus();
	}
	/** @param {ChatFile} file */
	async function takeBack(file) {
		if (!chat || locked) return;
		error = ''; removing = true;
		const id = chat.id;
		try {
			try {
				await client().takeBack(id, file.id);
				chat.attachments = chat.attachments.filter(f => f.id !== file.id);
			} catch {
				// A lost DELETE reply is ambiguous. If the read also fails, do
				// not send the file the learner has just asked to remove.
				unconfirmedRemoval = file.id;
				chat = await client().json('/chats/' + id);
				const found = chat?.attachments.find(f => f.id === file.id);
				if (found?.message_id) error = 'conflict';
				else if (found) { error = 'removalUnconfirmed'; return; }
			}
			unconfirmedRemoval = '';
			await refresh();
		} catch(e) { report(e); } finally { removing = false; }
	}
	async function leave() {
		busy = true; error = '';
		try { controller?.abort(); await client().json('/exit', 'POST', {}); left = true; }
		catch(e) { report(e); } finally { busy = false; }
	}
	/** @param {string} content */
	async function copy(content) {
		try { await navigator.clipboard.writeText(content); notice = 'copied'; } catch(e) { report(e); }
	}
</script>

<svelte:head><title>{ready ? t('title') : 'LAMB'}</title></svelte:head>
<svelte:window onkeydown={e => { if (sidebar && e.key === 'Escape') { toggleHistory(); } }} />

{#if ready && left}
	<main class="left"><p role="status">{t('left')}</p></main>
{:else if ready}
<div class="chat-shell" class:welcome={!chat && !question}>
	{#if sidebar}<button class="drawer-scrim" aria-label={t('closeHistory')} onclick={() => { toggleHistory(); }}></button>{/if}
	<nav class:shown={sidebar} id="chat-history" aria-label={t('history')}>
		<div class="brand"><img src="/img/lamb_icon.png" alt="" /><span>LAMB</span>
			<button class="icon mobile" bind:this={closeHistoryButton} aria-label={t('closeHistory')} onclick={() => { toggleHistory(); }}><CloseOutline/></button>
		</div>
		<button class="new" disabled={locked} onclick={reset}><PlusOutline size="sm"/>{t('newChat')}</button>
		<div class="tabs">
			<button disabled={locked} aria-pressed={!archived} onclick={() => archived=false}>{t('recent')}</button>
			<button disabled={locked} aria-pressed={archived} onclick={() => archived=true}>{t('archive')}</button>
		</div>
		<div class="history-list">
			{#each visibleChats as item (item.id)}
				<button class="item" title={item.title || t('newChat')} aria-current={chat?.id === item.id ? 'page' : undefined}
					disabled={locked} onclick={() => open(item.id)}><MessageDotsOutline size="sm"/><span>{item.title || t('newChat')}</span></button>
			{:else}<p class="empty-list">{t('empty')}</p>{/each}
		</div>
			<div class="leave">
			{#if dashboard}<a class="dashboard-link" href={'/lamb/v1/modules/chat/student/' + new URL(location.href).searchParams.get('activity') + '/dashboard'}>{t('dashboard')}</a>{/if}
			<button class="exit" disabled={busy || uploading || removing} onclick={leave}>{t('exit')}</button>
		</div>
	</nav>
	<main inert={sidebar}>
		<header>
			<button class="icon mobile" bind:this={historyButton} aria-controls="chat-history" aria-expanded={sidebar}
				aria-label={t('history')} onclick={toggleHistory}><OpenSidebarOutline/></button>
			{#if chat}
				<div class="chat-heading"><strong>{chat.title || t('newChat')}</strong><span>{assistantName}</span></div>
				<button class="icon" title={t('rename')} aria-label={t('rename')} disabled={locked || !!unconfirmedRemoval}
					onclick={() => { editing=!editing; title=chat?.title || ''; }}><EditOutline size="sm"/></button>
				<button class="icon" title={t(chat.archived ? 'restore' : 'archiveAction')} aria-label={t(chat.archived ? 'restore' : 'archiveAction')}
					disabled={locked || !!unconfirmedRemoval} onclick={() => update({archived:!chat?.archived})}>
					{#if chat.archived}<UndoOutline size="sm"/>{:else}<ArchiveOutline size="sm"/>{/if}
				</button>
			{:else}
				<select aria-label={t('assistant')} bind:value={assistant} disabled={locked || !assistants.length}>
					{#each assistants as a}<option value={a.id}>{a.name}</option>{/each}
				</select>
			{/if}
		</header>
		{#if editing}
			<form class="rename" onsubmit={e => { e.preventDefault(); if(title.trim()) update({title:title.trim()}); }}>
				<input aria-label={t('name')} bind:value={title} maxlength="255" required/>
				<button disabled={locked || !!unconfirmedRemoval}>{t('save')}</button>
				<button type="button" onclick={() => editing=false}>{t('cancel')}</button>
			</form>
		{/if}
		<section class="thread" bind:this={thread} {@attach node => documentLinks(node, citations)} aria-label={t('messages')}>
			{#if !chat && !question}
				<div class="greeting"><div class="tutor-mark"><img src="/img/lamb_icon.png" alt=""/></div><h1>{t('welcome')}</h1></div>
			{/if}
			{#each chat?.messages || [] as message (message.id)}
				{#if message.role === 'user' || message.role === 'assistant'}
					<article class:mine={message.role==='user'}>
						<h2>{#if message.role==='assistant'}<img src="/img/lamb_icon.png" alt=""/>{/if}{message.role === 'user' ? t('you') : assistantName || t('assistant')}</h2>
						<ChatMarkdown {sites} text={readable(message)}/>
						{#if message.interrupted}<p class="stopped-answer">{t('answerStopped')}</p>{/if}
						{#each shownWith(message.id) as file (file.id)}
							<a class="attachment" href={client().attachment(chat?.id || '',file.id)} download={file.filename}><PaperClipOutline size="sm"/>{file.filename}</a>
						{/each}
						{#if message.role==='assistant'}
							<button class="icon copy" title={t('copy')} aria-label={t('copy')} disabled={locked} onclick={() => copy(withFigures(message.content))}><FileCopyOutline size="sm"/></button>
						{/if}
					</article>
				{/if}
			{/each}
			{#each elsewhere as file (file.id)}
				<a class="attachment" href={client().attachment(chat?.id || '',file.id)} download={file.filename}><PaperClipOutline size="sm"/>{file.filename}</a>
			{/each}
			{#if question}
				<article class="mine"><h2>{t('you')}</h2><ChatMarkdown {sites} text={question} streaming/></article>
				<article><h2><img src="/img/lamb_icon.png" alt=""/>{assistantName}</h2><ChatMarkdown {sites} text={withFigures(reply)} streaming/></article>
			{/if}
		</section>
		<footer>
			{#if error}<p role="alert">{t(error)}</p>{/if}
			<p role="status">{controller ? t('answering') : notice ? t(notice) : chat?.read_only ? t('readOnlyHistory') : ''}</p>
			{#if historyUnavailable}
				<button class="discard-file" type="button" disabled={locked} onclick={start}>{$_('courseDashboard.retry')}</button>
			{:else if waiting && !locked}
				<button class="discard-file" type="button" onclick={() => reading ? checkAnswer() : chat && open(chat.id)}>{t('checkAnswer')}</button>
			{/if}
			{#if failedFile}
				<button class="discard-file" type="button" disabled={busy || uploading || removing}
					onclick={discardFile}>{t(uncertainFile ? 'checkUpload' : 'discardUpload')} ({failedFile})</button>
			{/if}
			{#if pending.length && !uploads.enabled && error !== 'uploadsOff'}<p role="alert">{t('uploadsOff')}</p>{/if}
			{#if pending.length}
				<ul class="pending-files" aria-label={t('attached')}>
					{#each pending as file (file.id)}
						<li><PaperClipOutline size="xs"/><span>{file.filename}</span>
							{#if file.truncated}<span role="status">{$_('studentChat.shortText',{values:{limit:uploads.text_limit}})}</span>{/if}
							<button type="button" class="icon" title={t('removeFile')} aria-label={t('removeFile') + ': ' + file.filename}
								disabled={locked || waiting || (!!unconfirmedRemoval && unconfirmedRemoval !== file.id)} onclick={() => takeBack(file)}><CloseOutline size="xs"/></button></li>
					{/each}
				</ul>
			{/if}
			{#if uploads.enabled && uploads.conversation_limit_bytes}
				<p class="file-limits">{$_('studentChat.limits', {values:{
					file: Number((selectedLimit / 1048576).toPrecision(4)), total: uploads.conversation_limit_bytes / 1048576
				}})}</p>
			{/if}
			{#if uploading || removing}<p role="status">{t(removing ? 'removing' : 'uploading')}</p>{/if}
			{#if tooLong}
				<p id="message-limit" role="alert">{$_('studentChat.messageLimit', {values:{limit:messageLimit}})}</p>
			{/if}
			<form class="composer" onsubmit={e => { e.preventDefault(); send(); }}>
				{#if uploads.enabled}
					<input class="file-picker" type="file" disabled={chat?.read_only} bind:this={picker} onchange={attach} tabindex="-1" aria-hidden="true"
						accept={'.txt,.md,.csv,.json,.pdf,.docx' + (readsPictures ? ',image/png,image/jpeg,image/gif,image/webp' : '')}/>
					<button class="icon attach" type="button" title={t('attach')} aria-label={t('attach')} onclick={() => picker?.click()}
						disabled={locked || waiting || !!failedFile || !!unconfirmedRemoval || chat?.archived || chat?.read_only || !assistants.length || pending.length >= 5}><PaperClipOutline size="sm"/></button>
				{/if}
				<textarea bind:this={composer} bind:value={draft} aria-label={t('message')} placeholder={t('composerPlaceholder')} rows="1"
					aria-invalid={tooLong ? 'true' : undefined} aria-describedby={tooLong ? 'message-limit' : undefined}
					disabled={busy || waiting || chat?.archived || chat?.read_only || !assistants.length}
					onkeydown={e => { if(e.key==='Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } }}></textarea>
				{#if controller}<button class="send" type="button" title={t('stop')} aria-label={t('stop')} onclick={() => controller?.abort()}><StopSolid size="sm"/></button>
				{:else}<button class="send" title={t('send')} aria-label={t('send')} disabled={!canSend}><ArrowUpOutline/></button>{/if}
			</form>
		</footer>
	</main>
</div>
{/if}
