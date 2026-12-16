# Transcribe a recording in Creator

In your personal Creator session, open **Sources of Knowledge** and select
**Transcribe audio**. The link appears when the deployment has enabled a
service for your organization.

1. Choose a speech service. Check the destination, permitted recording types
   and size before sending anything. The provider may retain the recording
   or charge for the request. Only send material you may share with it.
2. Select a recording. Use automatic detection or choose a spoken language.
3. Select **Send and transcribe**. Large recordings can take several minutes.
   **Stop waiting** stops the browser request. Work already accepted by the
   provider may continue. Check before resubmitting to avoid a second charge.
4. Review the text and correct any mistakes. Copy it or download the edited
   text as UTF-8. Leaving the page clears the editor. There is no transcript
   history in LAMB.

## Configure a service

The feature is off by default. A deployment operator sets
`LAMB_TRANSCRIPTION_FILE` to an absolute path **inside the backend**
containing a private JSON array. Use the numeric IDs of the organizations
authorized to send audio to each endpoint. Each endpoint needs a unique
short ID. A changed destination requires the Creator to reload the service
list and choose again.

Example using a [whisper.cpp server](https://github.com/ggml-org/whisper.cpp/blob/master/examples/server/README.md)
and an [OpenAI-compatible transcription endpoint](https://platform.openai.com/docs/guides/speech-to-text).
Replace the sample URLs, organization IDs, model and credentials before use.
The JSON belongs outside the source tree and web root.

```json
[
  {
    "id": "campus",
    "label": "Campus speech lab",
    "organizations": [2, 7],
    "api": "whisper.cpp",
    "endpoint": "http://speech:8080/inference",
    "max_mb": 100
  },
  {
    "id": "contract",
    "label": "Approved speech provider",
    "organizations": [7],
    "api": "openai",
    "endpoint": "https://service.example/v1/audio/transcriptions",
    "model": "replace-with-the-approved-model",
    "api_key": "replace-with-a-private-service-key",
    "max_mb": 24
  }
]
```

With Compose, set `LAMB_TRANSCRIPTION_FILE=/run/secrets/lamb_transcription`
and add a private override file that mounts the secret only on the backend
service. Give the service account read access.

```yaml
services:
  lamb:
    secrets:
      - lamb_transcription
secrets:
  lamb_transcription:
    file: /private/config/lamb-transcription.json
```

Use a trusted internal network for an unauthenticated local server. Use
HTTPS for network services carrying credentials. The backend forwards only
the recording under a generic filename, the selected language and the API's
required fields. It follows no redirects and never retries a billable request
automatically. There is no fallback to another service or to a chat API key.

## Limits

LAMB accepts PCM WAV for whisper.cpp. For the OpenAI-compatible API it
accepts WAV, MP3, M4A, Ogg, WebM and FLAC. The provider must support the
chosen format and a JSON response with a `text` field. Container checks are
preliminary. The provider handles decoding. LAMB does no format conversion
or automatic splitting.

Set the per-service upload ceiling to match the provider and reverse proxy.
The default is 24 decimal MB. The configurable range is 1 to 256 MB.
The backend accepts two concurrent recordings per worker, five minutes
for upload and about twenty minutes for transcription. The JSON reply
is limited to 2 MiB. The request uses temporary storage which closes after
the request, including failures. LAMB writes neither the recording nor the
transcript to its file library, database or browser storage.
