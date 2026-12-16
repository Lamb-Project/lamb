<script>
	import '../app.css';
	import { browser } from '$app/environment';
	import { onMount } from 'svelte';
	import { page } from '$app/stores';
	import { base } from '$app/paths';
	import Nav from '$lib/components/Nav.svelte';
	import Footer from '$lib/components/Footer.svelte';
	import AacSidebar from '$lib/components/aac/AacSidebar.svelte';
	import { sidebarOpen, sidebarWidth, sidebarMobile, frontendDestination } from '$lib/stores/aacStore.svelte';
	import { afterNavigate } from '$app/navigation';
	import { markWorkspaceDirty, clearWorkspaceDirty } from '$lib/services/frontendManage';
	afterNavigate(() => { clearWorkspaceDirty(); frontendDestination.set(null); });
	import { replaceSessionWithToken } from '$lib/session/sessionManager';
	import { get } from 'svelte/store';
	import { user } from '$lib/stores/userStore';
	import { goto } from '$app/navigation';
	import { needsLogin } from '$lib/utils/authGuard';
	import TakeoverBar from '$lib/components/TakeoverBar.svelte';
	import TakeoverNotices from '$lib/components/TakeoverNotices.svelte';
	import { takeoverReturn, returnFromTakeover } from '$lib/session/takeover';
	import ActivityReturnBar from '$lib/components/ActivityReturnBar.svelte';
	import { captureActivity, stripSessionParams } from '$lib/session/activityReturn';

	import { workspace, workspacePath, checkTeam, leaveTeam } from '$lib/session/team';
	import { locale } from '$lib/i18n';
	import { teamText } from '$lib/utils/teams';

	let { children } = $props();
	let guestClosed = $derived($page.url.pathname === base + '/teams' && $page.url.searchParams.get('closed') === '1');
	let allowedHere = $derived(!workspace || workspacePath($page.url.pathname));
	let sessionReady = $state(!workspace && !$page.url.searchParams.get('token'));
	let processingToken = $state(false);
	let processedToken = $state(/** @type {string | null} */ (null));
	let sessionError = $state(/** @type {string | null} */ (null));
	// Protected pages never render without a session; the landing page shows the login (#260, #218).
	let loginRequired = $derived(needsLogin($page.url.pathname, !!$user.isLoggedIn, base));
	$effect(() => {
		if (browser && workspace && sessionReady && !allowedHere) {
			goto(base + '/assistants', { replaceState: true });
		} else if (browser && !guestClosed && sessionReady && loginRequired) goto(`${base}/`, { replaceState: true });
	});
	// An administrator acting as a creator (#523); the page reloads on start and on return.
	const acting = browser && !workspace && !!takeoverReturn();
	$effect(() => {
		// The creator session ended or expired: restore the administrator's own session.
		if (acting && sessionReady && !$user.isLoggedIn) returnFromTakeover(false);
	});

	/** @param {URL} url */
	async function handleTokenLogin(url) {
		if (!browser) return;

		const token = url.searchParams.get('token');
		if (workspace) {
			if (token) window.location.replace(url.href);
			return;
		}
		if (!token) {
			sessionError = null;
			if (!processingToken) {
				sessionReady = true;
			}
			return;
		}

		if (processingToken || processedToken === token) {
			return;
		}

		processingToken = true;
		sessionReady = false;
		sessionError = null;

		try {
			if (!await replaceSessionWithToken(token)) return;
			processedToken = token;
			// A teacher who came from an LMS activity (#562): keep the way back for this tab. Only once
			// the new session is in place, because replacing a session forgets the previous activity.
			captureActivity(url);
		} catch (error) {
			console.error('Error bootstrapping session from URL token:', error);
			sessionError = error instanceof Error ? error.message : 'Failed to start session';
		} finally {
			// Neither the session token nor the return token stays in the address.
			window.history.replaceState({}, '', stripSessionParams(window.location.href));

			processingToken = false;
			sessionReady = true;
		}
	}

	onMount(() => {
		if (!browser) return;

		const verify = () => {
			if (!workspace) return;
			void checkTeam().then(ok => { sessionReady = ok; sessionError = null; })
				.catch(() => { sessionReady = false; sessionError = 'Team service unavailable'; });
		};
		verify();
		const expiry = workspace
			? window.setTimeout(leaveTeam, Math.max(0, workspace.expires_at * 1000 - Date.now()))
			: undefined;
		window.addEventListener('focus', verify);
		const unsubscribe = page.subscribe(($page) => {
			void handleTokenLogin($page.url);
		});

		// Cross-tab session reconciliation (#302). localStorage is shared across
		// tabs of the same browser, but each tab keeps its own in-memory user
		// store. If another tab logs in as a different user (or via an LTI
		// activity launch) or logs out, this tab's in-memory session goes stale
		// while the shared token changes underneath it — letting the previous
		// user linger here and act with the new token. The `storage` event fires
		// only in OTHER tabs, so when the auth token changes elsewhere we reload
		// to re-bootstrap cleanly from the current localStorage. (e.key is null
		// on a full localStorage.clear().)
		const onStorage = (/** @type {StorageEvent} */ e) => {
			if (e.key && e.key !== 'userToken') return;
			if (workspace) {
				if (workspace.personal) leaveTeam();
				return;
			}
			const current = get(user).token || null;
			const next = localStorage.getItem('userToken') || null;
			if (next !== current) {
				window.location.reload();
			}
		};
		window.addEventListener('storage', onStorage);

		return () => {
			unsubscribe();
			window.clearTimeout(expiry);
			window.removeEventListener('focus', verify);
			window.removeEventListener('storage', onStorage);
		};
	});
</script>

{#if guestClosed}
	<main class="mx-auto max-w-xl p-8 text-lg text-gray-800">{teamText($locale).end}</main>
{:else}
<div class="min-h-screen bg-gray-50 text-gray-900 flex flex-col">
	<div class="lamb-workspace" class:agent-open={!workspace && $sidebarOpen && !!$user.token} style:--aac-width={$sidebarWidth + "px"} inert={!workspace && $sidebarOpen && $sidebarMobile && !!$user.token}>
	{#if acting && sessionReady && $user.token}<TakeoverBar />{/if}
	<Nav />
	{#if !workspace && sessionReady && $user.token}<ActivityReturnBar />{/if}
	{#if !workspace && !acting && sessionReady && $user.token}<TakeoverNotices />{/if}


	<main oninputcapture={markWorkspaceDirty} onchangecapture={markWorkspaceDirty} class="w-full mx-auto py-6 sm:px-6 lg:px-8 flex-grow" class:aac-workspace={!workspace && $sidebarOpen && !!$user.token}>
		{#if sessionError}
			<div class="max-w-md mx-auto mt-12 bg-red-50 border border-red-200 rounded-lg p-6 text-center">
				<h2 class="text-lg font-semibold text-red-800">Unable to start session</h2>
				<p class="text-sm text-red-600 mt-2">{sessionError}</p>
				<a href="{base}/" class="mt-4 inline-block text-sm font-medium text-blue-600 hover:underline">
					Return to login
				</a>
			</div>
		{:else if sessionReady && allowedHere && !loginRequired}
			{@render children()}
		{/if}
	</main>

	<Footer />
	</div>
	{#if !workspace && sessionReady && $user.token}<AacSidebar hideFloatingLauncher={$page.url.pathname === `${base}/moodle` && ($page.url.searchParams.get('tab') === 'charts' || !!$page.url.searchParams.get('chart'))} />{/if}
</div>

{/if}

<style>
.lamb-workspace { min-height: 100vh; display: flex; flex-direction: column; min-width: 0; width: 100%; }
.lamb-workspace main { min-width: 0; overflow-x: auto; }
@media (min-width: 920px) { .lamb-workspace.agent-open { width: calc(100% - var(--aac-width)); } }
</style>
