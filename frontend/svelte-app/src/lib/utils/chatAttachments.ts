/** Files selected for the next Creator question. The server rechecks type and policy. */
export type Limits = {
    enabled: boolean
    limit_bytes: number
    max_bytes: number
    max_files: number
    text_limit: number
    pictures: boolean
}

export function acceptsImages(name: string) {
    return /\.(?:png|jpe?g|gif|webp)$/i.test(name)
}

export function fileProblem(files: File[], limits: Limits): string {
    if (!limits.enabled) return 'uploadsOff'
    if (files.length > limits.max_files) return 'tooManyFiles'
    let size = 0
    for (const file of files) {
        size += file.size
        if (file.size > limits.limit_bytes || size > limits.max_bytes) return 'tooLarge'
        if (!file.size) return 'fileType'
        if (acceptsImages(file.name)) {
            if (!limits.pictures) return 'noPictures'
        } else if (!/\.(?:txt|md|csv|json|pdf|docx)$/i.test(file.name)) return 'fileType'
    }
    return ''
}

export function withAttachments(payload: unknown, files: File[]) {
    const data = JSON.stringify(payload)
    if (!files.length) return data
    const form = new FormData()
    form.append('payload', data)
    for (const file of files) form.append('files', file)
    return form
}

export function uploadFailure(value: unknown): string {
    return typeof value === 'string' && ['tooManyFiles', 'uploadsOff', 'tooLarge', 'noPictures',
        'fileType', 'noText', 'readerBusy', 'tooMuchText', 'invalidUpload', 'missingSize'].includes(value) ? value : ''
}
