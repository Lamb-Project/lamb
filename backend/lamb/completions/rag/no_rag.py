from typing import Dict, Any, List, Optional
from lamb.lamb_classes import Assistant

def rag_processor(
    messages: List[Dict[str, Any]],
    assistant: Assistant = None,
    request: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    A RAG processor that returns an empty context.
    This is useful when you want to explicitly specify no RAG processing.
    """
    return {
        "context": "",
        "sources": []
    }

PROMPT_TEMPLATES = dict.fromkeys(("en", "es", "ca", "eu"), "{user_input}")

AAC_DESCRIPTION = 'Uses no external grounding context.'
