<script>
	import { onMount, tick } from 'svelte';
	import { _, locale, initI18n, waitLocale } from '$lib/i18n.js';
	import { activityClient } from '$lib/studentChat.js';
	import ChatMarkdown from '$lib/ChatMarkdown.svelte';
	import { EditOutline, PlusOutline, ArchiveOutline, UndoOutline, OpenSidebarOutline, CloseOutline,
		MessageDotsOutline, FileCopyOutline, ArrowUpOutline, StopSolid, PaperClipOutline } from 'flowbite-svelte-icons';
	import '@fontsource-variable/dm-sans/wght.css';
	import './student.css';

	let ready = $state(false), busy = $state(false), sidebar = $state(false), archived = $state(false);
	let assistants = $state([]), chats = $state([]), chat = $state(null), assistant = $state(0);
	let draft = $state(''), question = $state(''), reply = $state(''), editing = $state(false), title = $state('');
	let error = $state(''), notice = $state(''), controller = $state(null);
	let api = $state(), thread = $state(), composer = $state(), historyButton = $state(), closeHistoryButton = $state();
	$effect(() => { if ($locale) document.documentElement.lang = $locale; });
	const t = (key) => $_('studentChat.' + key);
	const visibleChats = $derived(chats.filter(c => Boolean(c.archived) === archived));
	const assistantName = $derived(assistants.find(a => a.id === (chat?.assistant_id ?? assistant))?.name || '');
	const canSend = $derived(!busy && !chat?.archived && assistants.some(a => a.id === (chat?.assistant_id ?? assistant)) && !!draft.trim());
	const knownErrors = ['invalidActivity','expired','unavailable','conflict','rate','failed','interrupted'];
	function report(e) { error = knownErrors.includes(e.message) ? e.message : 'failed'; }
	async function refresh() {
		const data = await api.json('/history');
		assistants = data.assistants;
		chats = data.chats;
		if (!assistants.some(a => a.id === assistant)) assistant = assistants[0]?.id ?? 0;
	}
	onMount(() => {
		let live = true;
		const desktop = matchMedia('(min-width:701px)');
		const resetDrawer = () => { if (desktop.matches) sidebar = false; };
		desktop.addEventListener('change', resetDrawer);
		(async () => {
			initI18n(); await waitLocale();
			try { api = activityClient(new URL(location.href).searchParams.get('activity')); await refresh(); }
			catch(e) { report(e); }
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
		chat = null; draft = ''; editing = false; sidebar = false; archived = false; error = ''; notice = '';
		await tick(); composer?.focus();
	}
	async function open(id) {
		busy = true; error = ''; notice = '';
		try {
			chat = await api.json('/chats/' + id); editing = false; sidebar = false; draft = '';
			await tick(); thread?.scrollTo(0, thread.scrollHeight);
		} catch(e) { report(e); } finally { busy = false; }
	}
	async function update(changes) {
		busy = true; error = '';
		try {
			await api.json('/chats/' + chat.id, 'PATCH', changes);
			chat = await api.json('/chats/' + chat.id); editing = false;
			await refresh();
			if ('archived' in changes) { archived = changes.archived; notice = archived ? 'archived' : 'restored'; }
		} catch(e) { report(e); } finally { busy = false; }
	}
	async function send() {
		if (!canSend) return;
		busy = true; error = ''; notice = ''; question = draft.trim(); reply = ''; draft = '';
		const request = new AbortController();
		const requestId=crypto.randomUUID();
		controller = request;
		try {
			if (!chat) {
				const created = await api.json('/chats', 'POST', { assistant_id: assistant });
				chat = await api.json('/chats/' + created.id);
			}
			await api.turn(chat.id, {content:question,revision:chat.revision,request_id:requestId}, request.signal, (chunk) => {
				const follow = thread && thread.scrollHeight - thread.scrollTop - thread.clientHeight < 120;
				reply += chunk;
				if (follow) tick().then(() => thread?.scrollTo(0,thread.scrollHeight));
			});
		} catch(e) {
			draft = question;
			if (request.signal.aborted) notice = 'stopped'; else report(e);
		} finally {
			try {
				if (chat) {
					chat = await api.json('/chats/' + chat.id);
					if (chat.messages.some(message => message.id === requestId)) {
						draft = ''; notice = ''; error = '';
					}
				}
				await refresh();
			}
			catch(e) { report(e); }
			question = ''; reply = ''; busy = false; controller = null;
			await tick(); composer?.focus();
		}
	}
	async function copy(content) {
		try { await navigator.clipboard.writeText(content); notice = 'copied'; } catch(e) { report(e); }
	}
</script>

<svelte:head><title>{ready ? t('title') : 'LAMB'}</title></svelte:head>
<svelte:window onkeydown={e => { if (sidebar && e.key === 'Escape') { toggleHistory(); } }} />

{#if ready}
<div class="chat-shell" class:welcome={!chat && !question}>
	{#if sidebar}<button class="drawer-scrim" aria-label={t('closeHistory')} onclick={() => { toggleHistory(); }}></button>{/if}
	<nav class:shown={sidebar} id="chat-history" aria-label={t('history')}>
		<div class="brand"><img src="/img/lamb_icon.png" alt="" /><span>LAMB</span>
			<button class="icon mobile" bind:this={closeHistoryButton} aria-label={t('closeHistory')} onclick={() => { toggleHistory(); }}><CloseOutline/></button>
		</div>
		<button class="new" disabled={busy} onclick={reset}><PlusOutline size="sm"/>{t('newChat')}</button>
		<div class="tabs">
			<button disabled={busy} aria-pressed={!archived} onclick={() => archived=false}>{t('recent')}</button>
			<button disabled={busy} aria-pressed={archived} onclick={() => archived=true}>{t('archive')}</button>
		</div>
		<div class="history-list">
			{#each visibleChats as item (item.id)}
				<button class="item" title={item.title || t('newChat')} aria-current={chat?.id === item.id ? 'page' : undefined}
					disabled={busy} onclick={() => open(item.id)}><MessageDotsOutline size="sm"/><span>{item.title || t('newChat')}</span></button>
			{:else}<p class="empty-list">{t('empty')}</p>{/each}
		</div>
	</nav>
	<main inert={sidebar}>
		<header>
			<button class="icon mobile" bind:this={historyButton} aria-controls="chat-history" aria-expanded={sidebar}
				aria-label={t('history')} onclick={toggleHistory}><OpenSidebarOutline/></button>
			{#if chat}
				<div class="chat-heading"><strong>{chat.title || t('newChat')}</strong><span>{assistantName}</span></div>
				<button class="icon" title={t('rename')} aria-label={t('rename')} disabled={busy}
					onclick={() => { editing=!editing; title=chat.title; }}><EditOutline size="sm"/></button>
				<button class="icon" title={t(chat.archived ? 'restore' : 'archiveAction')} aria-label={t(chat.archived ? 'restore' : 'archiveAction')}
					disabled={busy} onclick={() => update({archived:!chat.archived})}>
					{#if chat.archived}<UndoOutline size="sm"/>{:else}<ArchiveOutline size="sm"/>{/if}
				</button>
			{:else}
				<select aria-label={t('assistant')} bind:value={assistant} disabled={busy || !assistants.length}>
					{#each assistants as a}<option value={a.id}>{a.name}</option>{/each}
				</select>
			{/if}
		</header>
		{#if editing}
			<form class="rename" onsubmit={e => { e.preventDefault(); if(title.trim()) update({title:title.trim()}); }}>
				<input aria-label={t('name')} bind:value={title} maxlength="255" required/>
				<button disabled={busy}>{t('save')}</button>
				<button type="button" onclick={() => editing=false}>{t('cancel')}</button>
			</form>
		{/if}
		<section class="thread" bind:this={thread} aria-label={t('messages')}>
			{#if !chat && !question}
				<div class="greeting"><div class="tutor-mark"><img src="/img/lamb_icon.png" alt=""/></div><h1>{t('welcome')}</h1></div>
			{/if}
			{#each chat?.messages || [] as message (message.id)}
				{#if message.role === 'user' || message.role === 'assistant'}
					<article class:mine={message.role==='user'}>
						<h2>{#if message.role==='assistant'}<img src="/img/lamb_icon.png" alt=""/>{/if}{message.role === 'user' ? t('you') : assistantName || t('assistant')}</h2>
						<ChatMarkdown text={typeof message.content === 'string' ? message.content : ''}/>
						{#if message.role==='assistant'}
							<button class="icon copy" title={t('copy')} aria-label={t('copy')} disabled={busy} onclick={() => copy(message.content)}><FileCopyOutline size="sm"/></button>
						{/if}
					</article>
				{/if}
			{/each}
			{#each chat?.attachments || [] as file (file.id)}
				<a class="attachment" href={api.attachment(chat.id,file.id)} download={file.filename}><PaperClipOutline size="sm"/>{file.filename}</a>
			{/each}
			{#if question}
				<article class="mine"><h2>{t('you')}</h2><ChatMarkdown text={question} streaming/></article>
				<article><h2><img src="/img/lamb_icon.png" alt=""/>{assistantName}</h2><ChatMarkdown text={reply} streaming/></article>
			{/if}
		</section>
		<footer>
			{#if error}<p role="alert">{t(error)}</p>{/if}
			<p role="status">{controller ? t('answering') : notice ? t(notice) : ''}</p>
			<form class="composer" onsubmit={e => { e.preventDefault(); send(); }}>
				<textarea bind:this={composer} bind:value={draft} aria-label={t('message')} placeholder={t('composerPlaceholder')} maxlength="16000" rows="1"
					disabled={busy || chat?.archived || !assistants.length}
					onkeydown={e => { if(e.key==='Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } }}></textarea>
				{#if controller}<button class="send" type="button" title={t('stop')} aria-label={t('stop')} onclick={() => controller.abort()}><StopSolid size="sm"/></button>
				{:else}<button class="send" title={t('send')} aria-label={t('send')} disabled={!canSend}><ArrowUpOutline/></button>{/if}
			</form>
		</footer>
	</main>
</div>
{/if}
