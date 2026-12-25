"""The auxiliary model: the organization's small/fast model, else LAMB LEGATUS's own driver.

Used for bounded side work (approval sentences, reading a Moodle document) so the main
conversation never carries the source. Credentials stay here; callers get provider/model only.
"""
import re


def small_fast_target(owner):
    """Endpoint of the configured small/fast model, or ValueError when none is usable."""
    from lamb.completions.org_config_resolver import OrganizationConfigResolver
    resolver = OrganizationConfigResolver(owner)
    selected = resolver.get_small_fast_model_config()
    provider, model = selected.get('provider'), selected.get('model')
    config = resolver.get_provider_config(provider) if provider else {}
    if not model or provider not in {'openai', 'ollama'} or not config or config.get('enabled') is False:
        raise ValueError('Small/fast model unavailable')
    base, key = config.get('base_url'), config.get('api_key')
    if provider == 'ollama':
        if not base: raise ValueError('Small/fast model endpoint unavailable')
        base = base.rstrip('/')
        if not base.endswith('/v1'): base += '/v1'
        key = key or 'ollama'
    if not key: raise ValueError('Small/fast model credentials unavailable')
    target = {'provider': provider, 'model': model, 'base_url': base, 'api_key': key}
    from lamb.aac.context_budget import utility_budget
    from lamb.aac.preferences import agent_settings
    organization = getattr(resolver, 'organization', None)
    if isinstance(organization, dict):
        bound = utility_budget(agent_settings(organization.get('config')), provider, model, base)
        if bound is not None:
            target['context_budget'] = bound
    return target


def helper_target(owner):
    """Small/fast model when configured; otherwise the driver already disclosed for LAMB LEGATUS."""
    try:
        return small_fast_target(owner)
    except ValueError:
        pass
    from fastapi import HTTPException
    from lamb.aac.driver import resolve_driver
    from lamb.completions.org_config_resolver import OrganizationConfigResolver
    try:
        target = resolve_driver(OrganizationConfigResolver(owner))
    except HTTPException as exc:
        raise ValueError(f'No helper model is configured: {exc.detail}') from None
    return {k: target[k] for k in ('provider', 'model', 'base_url', 'api_key', 'context_budget') if k in target}


def request_options(model):
    """Side work without tools. Reasoning is off where the family allows it, so that it cannot use up a short answer."""
    return {'reasoning_effort': 'none'} if re.match(r'gpt-(5\.6|6(\.\d+)?-(terra|luna))(-|$)', model.lower()) else {}


def tool_options(model):
    """OpenAI models from GPT-5.6 refuse function tools on Chat Completions unless reasoning is off.

    A few of them (gpt-6-astra, gpt-6.1-sol and later Astra and Sol) cannot turn it off. They refuse tools either way.
    """
    return {'reasoning_effort': 'none'} if re.match(r'gpt-(5\.[6-9]|6)([.-]|$)', model.lower()) else {}
