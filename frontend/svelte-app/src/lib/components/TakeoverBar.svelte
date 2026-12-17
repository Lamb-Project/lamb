<script>
	/** Shown while an administrator acts as a creator (#523). */
	import { onDestroy, onMount } from 'svelte';
	import { locale } from 'svelte-i18n';
	import { get } from 'svelte/store';
	import { user } from '$lib/stores/userStore';
	import { supportView } from '$lib/services/teams';
	import { openTeam } from '$lib/session/team';
	import { teamText } from '$lib/utils/teams';
	import { currentTakeover } from '$lib/services/takeoverService';
	import { returnFromTakeover } from '$lib/session/takeover';
	import { takeoverText, fill, when } from '$lib/utils/takeoverText';

	const text = $derived(takeoverText($locale));
	const labels = $derived(teamText($locale));
	const token = get(user).token;
	const sameSession = () => !leaving && token && get(user).token === token
		&& localStorage.getItem('userToken') === token;
	let selected = $state(0);
	let opening = $state(false);
	let failed = $state(false);
	/** @type {any} */
	let info = $state(null);
	let leaving = $state(false);

	let isMounted = true;
	onDestroy(() => { isMounted = false; });
	onMount(async () => {
		try {
			const result = await currentTakeover(token || '');
			if (!isMounted || !sameSession()) return;
			info = result;
			selected = info?.teams?.[0]?.team_id || 0;
			// Ended in another tab or expired: go back to the administrator's own account.
			if (!info?.active) await returnFromTakeover(false);
		} catch {
			if (isMounted && sameSession()) await returnFromTakeover(false);
		}
	});

	async function viewTeam() {
		if (!isMounted || !sameSession() || !selected || opening) return;
		const id = selected;
		opening = true;
		failed = false;
		try {
			const session = await supportView(id, token || '');
			if (!isMounted || !sameSession()) return;
			if (session.support !== true || session.team?.team_id !== id) {
				failed = true;
				return;
			}
			openTeam(session);
		} catch {
			if (isMounted && sameSession()) failed = true;
		} finally {
			if (isMounted) opening = false;
		}
	}

	async function back() {
		if (!sameSession()) return;
		leaving = true;
		await returnFromTakeover(true);
	}
</script>

{#if info?.active}
	<div class="takeover-bar" role="status">
		<span>
			<strong>{fill(text.acting, { name: info.user?.name || '', email: info.user?.email || '' })}</strong>
			· {fill(text.until, { time: when(info.expires_at, $locale, true) })}
		</span>
		{#if info.teams?.length}
			<div data-team-support>
				<label>
					{labels.supportSelect}
					<select bind:value={selected} disabled={leaving || opening}>
						{#each info.teams as team}
							<option value={team.team_id}>{team.organization_name} › {team.name}</option>
						{/each}
					</select>
				</label>
				<button type="button" onclick={viewTeam} disabled={leaving || opening}>
					{opening ? labels.busy : labels.viewTeam}
				</button>
				{#if failed}<span role="alert">{labels.error}</span>{/if}
			</div>
		{/if}
		<button type="button" onclick={back} disabled={leaving}>{text.back}</button>
	</div>
{/if}

<style>
	.takeover-bar { position: sticky; top: 0; z-index: 60; display: flex; flex-wrap: wrap; gap: 0.5rem 1rem;
		align-items: center; justify-content: center; padding: 0.5rem 1rem; background: #7c2d12; color: #fff; font-size: 0.875rem; }
	.takeover-bar button { background: #fff; color: #7c2d12; border-radius: 0.375rem; padding: 0.25rem 0.75rem; font-weight: 600; }
	[data-team-support], label { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
	select { max-width: min(18rem, 80vw); background: white; color: #431407; border-radius: .375rem; padding: .25rem; }
	.takeover-bar button:disabled { opacity: 0.6; }
</style>
