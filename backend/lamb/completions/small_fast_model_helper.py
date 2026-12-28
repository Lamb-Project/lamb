"""
Helper utilities for plugins to invoke the small-fast-model
"""

from typing import List, Dict, Any, Optional
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="API")


def rewriting_model(small_fast: Optional[Dict[str, str]], default: Optional[Dict[str, str]]) -> Dict[str, str]:
    """The model that rewrites a follow-up question before the search: the small-fast model, else the default one."""
    for role, chosen in (("small-fast model", small_fast), ("default model", default)):
        if chosen and chosen.get("provider") and chosen.get("model"):
            return {"provider": chosen["provider"], "model": chosen["model"], "role": role}
    return {}


async def invoke_small_fast_model(
    messages: List[Dict[str, Any]],
    assistant_owner: str,
    stream: bool = False,
    body: Optional[Dict[str, Any]] = None
) -> Any:
    """
    Convenience function for plugins to invoke the organization's small-fast-model,
    or its default model when it has no small-fast-model
    
    Args:
        messages: List of conversation messages
        assistant_owner: Email of assistant owner (for org resolution)
        stream: Whether to stream the response
        body: Optional request body parameters
    
    Returns:
        LLM response (format depends on connector)
    
    Raises:
        ValueError: If neither model is configured
        Exception: If the connector fails
    
    Example:
        ```python
        # In a RAG processor
        response = await invoke_small_fast_model(
            messages=[{"role": "user", "content": "Rewrite this query: ..."}],
            assistant_owner=assistant.owner
        )
        ```
    """
    try:
        small_fast_config = get_small_fast_model_info(assistant_owner)

        provider = small_fast_config.get('provider')
        model = small_fast_config.get('model')
        
        if not provider or not model:
            raise ValueError(
                "This organization has no small-fast model and no default model. "
                "Please configure one in the organization settings."
            )
        
        logger.info(f"Invoking small-fast-model: {provider}/{model}")
        
        # Import and call the appropriate connector
        if provider == 'openai':
            from lamb.completions.connectors import openai
            return await openai.llm_connect(
                messages=messages,
                stream=stream,
                body=body,
                llm=model,  # Explicitly use the small-fast-model
                assistant_owner=assistant_owner,
                use_small_fast_model=False  # Don't trigger the flag since we're explicitly setting llm
            )
        
        elif provider == 'ollama':
            from lamb.completions.connectors import ollama
            return await ollama.llm_connect(
                messages=messages,
                stream=stream,
                body=body,
                llm=model,
                assistant_owner=assistant_owner,
                use_small_fast_model=False
            )
        
        elif provider == 'anthropic':
            from lamb.completions.connectors import anthropic
            return await anthropic.llm_connect(
                messages=messages,
                stream=stream,
                body=body,
                llm=model,
                assistant_owner=assistant_owner,
                use_small_fast_model=False
            )
        
        else:
            raise ValueError(f"Unsupported provider for small-fast-model: {provider}")
    
    except Exception as e:
        logger.error("Fast model invocation failed (%s)", type(e).__name__)
        raise


def get_small_fast_model_info(assistant_owner: str) -> Dict[str, str]:
    """
    Get the configured small-fast-model, or the default model when there is none
    
    Args:
        assistant_owner: Email of assistant owner
    
    Returns:
        Dict with 'provider', 'model' and 'role' keys, empty when neither is configured
    """
    config_resolver = OrganizationConfigResolver(assistant_owner)
    return rewriting_model(config_resolver.get_small_fast_model_config(),
                           config_resolver.get_global_default_model_config())


def is_small_fast_model_configured(assistant_owner: str) -> bool:
    """
    Check if the organization has a small-fast-model, or a default model to use instead
    
    Args:
        assistant_owner: Email of assistant owner
    
    Returns:
        True if configured, False otherwise
    """
    config = get_small_fast_model_info(assistant_owner)
    return bool(config.get('provider') and config.get('model'))


def query_rewrite_note(rewriter: Dict[str, str], provider_ready: bool, retrieval: str) -> str:
    """What a RAG processor that rewrites its query does in one organization. rewriter comes from rewriting_model().

    For LEGATUS's capability map (JAP DEMO-07). Without a small-fast or a default model, or when its
    provider is not an enabled connector here, every rewrite fails and the processor queries with the
    last user message. retrieval says how the processor's retrieval differs from simple_rag's.
    """
    provider, model, role = (rewriter.get(key) for key in ('provider', 'model', 'role'))
    missing = 'When a needed passage is missing, look at RAG_Top_k and the knowledge base contents.'
    if not (provider and model):
        cause = 'This organization has no small-fast model and no default model'
    elif not provider_ready:
        cause = (f"This organization's {role} ({provider}/{model}) uses {provider}, "
                 'which is not an enabled connector here')
    else:
        return (f"Rewrites the query from the last turns of the conversation with this organization's "
                f"{role} ({provider}/{model}); if that call fails it queries with the last user message. {retrieval} "
                'It helps follow-up questions that depend on earlier turns. A first question has no earlier turns, '
                f'so it gets at most a rewording. {missing}')
    return (f'{cause}, so this processor queries with the last user message, the same query simple_rag sends. '
            f'{retrieval} Switching to it from simple_rag does not change which chunks are retrieved. {missing}')
