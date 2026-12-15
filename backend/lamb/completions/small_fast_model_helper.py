"""
Helper utilities for plugins to invoke the small-fast-model
"""

from typing import List, Dict, Any, Optional
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="API")


async def invoke_small_fast_model(
    messages: List[Dict[str, Any]],
    assistant_owner: str,
    stream: bool = False,
    body: Optional[Dict[str, Any]] = None
) -> Any:
    """
    Convenience function for plugins to invoke the organization's small-fast-model
    
    Args:
        messages: List of conversation messages
        assistant_owner: Email of assistant owner (for org resolution)
        stream: Whether to stream the response
        body: Optional request body parameters
    
    Returns:
        LLM response (format depends on connector)
    
    Raises:
        ValueError: If small-fast-model is not configured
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
        # Get small-fast-model configuration
        config_resolver = OrganizationConfigResolver(assistant_owner)
        small_fast_config = config_resolver.get_small_fast_model_config()
        
        provider = small_fast_config.get('provider')
        model = small_fast_config.get('model')
        
        if not provider or not model:
            raise ValueError(
                "Small-fast-model is not configured for this organization. "
                "Please configure it in the organization settings."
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
        
        elif provider == 'google':
            from lamb.completions.connectors import google
            return await google.llm_connect(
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
    Get information about the configured small-fast-model
    
    Args:
        assistant_owner: Email of assistant owner
    
    Returns:
        Dict with 'provider' and 'model' keys
    """
    config_resolver = OrganizationConfigResolver(assistant_owner)
    return config_resolver.get_small_fast_model_config()


def is_small_fast_model_configured(assistant_owner: str) -> bool:
    """
    Check if small-fast-model is configured for the organization
    
    Args:
        assistant_owner: Email of assistant owner
    
    Returns:
        True if configured, False otherwise
    """
    config = get_small_fast_model_info(assistant_owner)
    return bool(config.get('provider') and config.get('model'))


def query_rewrite_note(small_fast_model: Dict[str, str], provider_ready: bool, retrieval: str) -> str:
    """What a RAG processor that rewrites its query with the small-fast model does in one organization.

    For LEGATUS's capability map (JAP DEMO-07). Without a small-fast model, or when its provider is
    not an enabled connector here, every rewrite fails and the processor queries with the last user
    message. retrieval says how the processor's retrieval differs from simple_rag's.
    """
    provider, model = small_fast_model.get('provider'), small_fast_model.get('model')
    missing = 'When a needed passage is missing, look at RAG_Top_k and the knowledge base contents.'
    if not (provider and model):
        cause = 'This organization has no small-fast model'
    elif not provider_ready:
        cause = (f"This organization's small-fast model ({provider}/{model}) uses {provider}, "
                 'which is not an enabled connector here')
    else:
        return (f"Rewrites the query from the last turns of the conversation with this organization's small-fast "
                f"model ({provider}/{model}); if that call fails it queries with the last user message. {retrieval} "
                'It helps follow-up questions that depend on earlier turns. A first question has no earlier turns, '
                f'so it gets at most a rewording. {missing}')
    return (f'{cause}, so this processor queries with the last user message, the same query simple_rag sends. '
            f'{retrieval} Switching to it from simple_rag does not change which chunks are retrieved. {missing}')
