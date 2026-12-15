<script lang="ts">
    import { _ } from '$lib/i18n'
    import { apiFetch } from '$lib/services/apiClient'
    import { fileProblem, type Limits } from '$lib/utils/chatAttachments'

    let { assistantId, disabled, files = $bindable([]), error = $bindable('') }: {
        assistantId: string | number | null
        disabled: boolean
        files: File[]
        error: string
    } = $props()

    let policy = $state<Limits | null>(null)
    let picker = $state<HTMLInputElement>()
    let retry = $state(0)
    let unavailable = $state(false)
    const size = (n: number) => Number((n / 1048576).toPrecision(4))

    $effect(() => {
        const id = assistantId
        void retry
        policy = null
        unavailable = false
        files = []
        error = ''
        if (!id) return
        const controller = new AbortController()
        apiFetch(`/assistant/${id}/chat/attachments`, { signal: controller.signal })
            .then(async response => {
                if (!response.ok) throw new Error('policy')
                const value = await response.json()
                if (!controller.signal.aborted) policy = value
            }).catch(() => {
                if (!controller.signal.aborted) unavailable = true
            })
        return () => controller.abort()
    })

    function choose(incoming: FileList | null) {
        if (!policy || !incoming?.length || disabled) return
        const selected = [...files, ...Array.from(incoming)]
        error = fileProblem(selected, policy)
        if (!error) files = selected
    }

    function remove(index: number) {
        files = files.filter((_, n) => n !== index)
        error = ''
    }
</script>

{#if unavailable}
    <button class="text-sm underline" type="button" disabled={disabled} onclick={() => retry++}>
        {$_('chatFiles.retry')}
    </button>
{:else if policy?.enabled}
    <div class="mb-2 space-y-1 text-sm" data-aac-transient>
        <input bind:this={picker} type="file" multiple hidden {disabled}
            accept={'.txt,.csv,.md,.json,.pdf,.docx' + (policy.pictures ? ',.png,.jpg,.jpeg,.gif,.webp' : '')}
            onchange={() => { if (picker) { choose(picker.files); picker.value = ''; } }} />
        <button type="button" disabled={disabled || files.length >= policy.max_files}
            class="rounded-md border bg-white px-3 py-1 font-medium text-gray-800 disabled:opacity-50"
            ondragover={event => event.preventDefault()}
            ondrop={event => { event.preventDefault(); choose(event.dataTransfer?.files ?? null); }}
            onclick={() => picker?.click()}>{$_('chatFiles.attach')}</button>
        <span class="text-xs text-gray-600">{$_('chatFiles.limits', { values: {
            count: policy.max_files, size: size(policy.limit_bytes), total: size(policy.max_bytes)
        }})}</span>
        {#if files.length}
            <p class="text-xs text-gray-700">{$_('chatFiles.temporary', {values:{limit:policy.text_limit}})}</p>
            <ul class="flex flex-wrap gap-2">
                {#each files as file, index}
                    <li class="flex max-w-full items-center gap-1 rounded bg-white px-2 py-1">
                        <span class="truncate" title={file.name}>{file.name}</span>
                        <button type="button" {disabled} aria-label={$_('chatFiles.remove',{values:{file:file.name}})}
                            class="rounded px-2 text-base" onclick={() => remove(index)}>×</button>
                    </li>
                {/each}
            </ul>
            {#if disabled}<p role="status">{$_('chatFiles.sending')}</p>{/if}
        {/if}
    </div>
{/if}
{#if error}<p role="alert" class="mb-2 text-sm text-red-700">{$_('chatFiles.' + error)}</p>{/if}
