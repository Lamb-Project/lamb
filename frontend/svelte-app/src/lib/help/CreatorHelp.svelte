<script lang="ts">
    import { _, locale } from '$lib/i18n';
    import { guideFor } from './guide';
    import { renderMarkdownSafe } from '$lib/utils/sanitize';

    let dialog: HTMLDialogElement;
    let open = $state(false);
    const guide = $derived(guideFor($locale));

    function show() {
        open = true;
        dialog.showModal();
        dialog.scrollTop = 0;
    }
</script>

<button type="button" class="text-[#2271b3] hover:text-[#195a91] underline cursor-pointer"
    aria-haspopup="dialog" onclick={show}>
    {$locale ? $_('nav.help') : 'Help'}
</button>

<dialog bind:this={dialog} onclose={() => open = false} aria-labelledby="creator-help-title"
    class="m-auto w-11/12 max-w-2xl max-h-[85dvh] rounded-xl text-left shadow-lg backdrop:bg-black/40">
    <header class="sticky top-0 bg-white border-b px-5 py-3 flex items-center justify-between gap-3">
        <h1 class="font-semibold text-lg text-gray-900" id="creator-help-title">
            {$locale ? $_('help.title') : 'LAMB Help'}
        </h1>
        <button type="button" class="border rounded px-3 py-1.5 text-[#173f64] cursor-pointer" onclick={() => dialog.close()}>
            {$locale ? $_('help.close') : 'Close'}
        </button>
    </header>
    {#if open}
        <article class="prose prose-sm max-w-none px-5 sm:px-7 py-5 text-gray-800" lang={guide.lang}>
            {@html renderMarkdownSafe(guide.markdown, { breaks: false })}
        </article>
    {/if}
</dialog>
