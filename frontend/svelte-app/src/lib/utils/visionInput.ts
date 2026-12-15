type Declaration = { capabilities?: { vision_input?: boolean } } | undefined | null;

/** A model declaration takes precedence. Unknown models retain the legacy connector behavior. */
export function visionSupport(connector: string, plugin: Declaration, model: Declaration) {
    const declared = model?.capabilities?.vision_input ?? plugin?.capabilities?.vision_input;
    if (typeof declared === 'boolean') return declared ? 'supported' : 'unsupported';
    if (connector === 'banana_img') return 'supported';
    if (connector === 'openai') return 'unconfirmed';
    return 'unavailable';
}

/** Only an allowlisted error goes into a translated alert. Never treat transport errors as answers. */
export function chatEvent(data: string) {
    let value;
    try { value = JSON.parse(data); } catch { return undefined; }
    if (value?.error) {
        throw new Error(value.error.code === 'imageRejected' ? 'imageRejected' : 'failed');
    }
    return value;
}
