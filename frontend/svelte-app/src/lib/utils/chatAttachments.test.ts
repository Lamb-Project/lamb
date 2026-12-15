import { describe, expect, it } from 'vitest'
import { fileProblem, uploadFailure, withAttachments } from './chatAttachments'
import en from '$lib/locales/en.json'
import ca from '$lib/locales/ca.json'
import es from '$lib/locales/es.json'
import eu from '$lib/locales/eu.json'

const limits = { enabled: true, pictures: false, max_bytes: 10, limit_bytes: 6, max_files: 2, text_limit: 20 }
const text = new File(['book'], 'field.MD')
const big = new File(['abcdef'], 'notes.txt')
const image = new File(['x'], 'image.jpg')

describe('temporary Creator attachments', () => {
    it('checks enabled status, type and individual, total and count limits', () => {
        expect(fileProblem([text], {...limits, enabled:false})).toBe('uploadsOff')
        expect(fileProblem([text, big], limits)).toBe('')
        expect(fileProblem([big, big], limits)).toBe('tooLarge')
        expect(fileProblem([big], {...limits, limit_bytes:5})).toBe('tooLarge')
        expect(fileProblem([text, text, text], limits)).toBe('tooManyFiles')
        expect(fileProblem([new File([], 'empty.pdf')], limits)).toBe('fileType')
        expect(fileProblem([new File(['x'], 'notes.csv.exe')], limits)).toBe('fileType')
        expect(fileProblem([image], limits)).toBe('noPictures')
        expect(fileProblem([image], {...limits, pictures:true})).toBe('')
    })

    it('keeps ordinary JSON requests and orders multipart files separately from history', () => {
        const payload = {messages:[{role:'user', content:'Read this.'}]}
        expect(withAttachments(payload, [])).toBe(JSON.stringify(payload))
        const body = withAttachments(payload, [text, big])
        expect(body).toBeInstanceOf(FormData)
        if (typeof body !== 'string') {
            expect(body.get('payload')).toBe(JSON.stringify(payload))
            expect(body.getAll('files').map(f => (f as File).name)).toEqual([text.name,big.name])
        }
    })

    it('allows only known error codes with translations in all four languages', () => {
        expect(uploadFailure('server trace')).toBe('')
        for (const locale of [ca,es,eu]) {
            expect(Object.keys(locale.chatFiles)).toEqual(Object.keys(en.chatFiles))
            expect(locale.chatFiles.tooMuchText).toBeTruthy()
        }
        expect(uploadFailure('tooMuchText')).toBe('tooMuchText')
    })
})
