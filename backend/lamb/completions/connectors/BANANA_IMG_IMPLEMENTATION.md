# Gemini image connector for LAMB 0.9

[Request flow](BANANA_IMG_FLOW.md) · [Connector](banana_img.py) · [Catalog resolution](../image_models.py) · [Picture input](../image_parts.py)

## Configuration

Enable the image connector with `PLUGIN_BANANA_IMG=ENABLE`. Configure each participating organization's Google provider with a private API key, enabled flag, image model IDs and a default from that list. Startup variables can initialize the system organization. A later change to a saved catalog takes effect without reloading the connector. The installed Google SDK runs in API key mode.

Use a separate text provider for ordinary text assistants. Retiring a text model cannot turn a text assistant into an image generator. Disabling the Google provider stops its image assistants.

### Granting access

In **Org Admin → Settings → API** save the Google key and model list. To rotate the key, type a new one. Leaving it blank preserves the saved key. The settings page shows whether a key is present and never returns its value.

New keys configured here start with individual grants. Existing installations with a configured, enabled Google provider keep their previous access until an administrator changes the default. In **Org Admin → Users** select the organization default, allow or block image generation for each Creator. Explicit choices take precedence over the default. Disabling the provider stops generation for everyone.

The assistant owner's permission applies to Creator, activity launches and application keys. Revoking permission leaves the assistant, activity bindings and previous conversations intact. The owner can change to a text connector. Restoring permission makes existing image assistants available again if their model and provider are still enabled.

## Inputs and outputs

The connector accepts image data URLs from the native chat and public HTTP or HTTPS image links. Use a direct link to a JPEG, PNG, GIF or WebP file. Server-side downloads refuse nonpublic destinations and redirects. A combined image input cannot exceed the installation's upload ceiling. The student activity's own upload and conversation limits still apply.

The default output is JPEG. The optional `output_mime_type` setting also accepts `image/png` or `image/webp`. When requested, the SDK receives an aspect ratio of `1:1`, `3:4`, `4:3`, `16:9` or `9:16`. The service determines which images it returns.

Generated images have public links of the form `/static/public/{creator_id}/img/{filename}`. The installation's web host supplies the link origin. The owner is the assistant's Creator, including when a student asks for an image. Treat any generated image as accessible to people who have its link.

## Verification

Run the [offline connector suite](../../../tests/test_gemini_images.py) from the backend directory.

```sh
python -m pytest -q tests/test_gemini_images.py tests/test_vision_rejection.py
```

The tests send a synthetic one-pixel image through the installed SDK with a mock HTTP transport. They exercise catalog selection, the student attachment and chat path, output files, usage and error handling. They do not measure a live model's availability, quality or price.
