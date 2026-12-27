import json
import requests
from typing import Dict, Any, List, Optional
from lamb.lamb_classes import Assistant
from lamb.completions.org_config_resolver import OrganizationConfigResolver
from lamb.logging_config import get_logger
from lamb.completions.source_urls import KB_SERVER_TIMEOUT, kb_file_url
from lamb.completions.passage_sources import passage, source_title
from lamb import service_log

logger = get_logger(__name__, component="RAG")


def rag_processor(
    messages: List[Dict[str, Any]],
    assistant: Assistant = None,
    request: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Synchronous RAG processor that returns context from the knowledge base server
    using the last user message as a query.
    """
    logger.debug("Retrieving context for %d messages", len(messages))

    # Create a JSON-serializable dictionary from the assistant
    assistant_dict = {}
    if assistant:
        # Use a simple approach with a set of known fields
        for key in ['id', 'name', 'description', 'system_prompt', 'prompt_template', 'RAG_collections', 'RAG_Top_k', 'published', 'published_at']:
            if hasattr(assistant, key):
                try:
                    value = getattr(assistant, key)
                    # Check if the value is JSON serializable
                    json.dumps({key: value})
                    assistant_dict[key] = value
                except Exception:
                    logger.debug("Skipped a non-serializable assistant attribute")
                    assistant_dict[key] = str(value)

    # Extract the last user message
    last_user_message = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            last_user_message = msg.get("content", "")
            break

    # Check if we have what we need to make a query
    if not assistant or not hasattr(assistant, 'RAG_collections') or not assistant.RAG_collections:
        error_message = "No RAG collections specified in the assistant configuration"
        logger.error(f"RAG processing failed: {error_message}")
        return {
            "context": "",
            "error": error_message,
            "sources": [],
            "assistant_data": assistant_dict
        }

    if not last_user_message:
        error_message = "No user message found to use for the query"
        logger.error(f"RAG processing failed: {error_message}")
        return {
            "context": "",
            "error": error_message,
            "sources": [],
            "assistant_data": assistant_dict
        }

    # Parse the collection IDs from RAG_collections
    collections = assistant.RAG_collections.split(',')
    if not collections:
        error_message = "RAG_collections is empty or improperly formatted"
        logger.error(f"RAG processing failed: {error_message}")
        return {
            "context": "",
            "error": error_message,
            "sources": [],
            "assistant_data": assistant_dict
        }

    # Clean up collection IDs
    collections = [cid.strip() for cid in collections if cid.strip()]
    logger.info("Retrieving from %d collections", len(collections))

    # Get the top_k value or use a default
    top_k = getattr(assistant, 'RAG_Top_k', 3)

    config_resolver = OrganizationConfigResolver(assistant.owner)
    kb_config = config_resolver.get_knowledge_base_config()
    KB_SERVER_URL = kb_config.get("server_url")
    KB_API_KEY = kb_config.get("api_token")
    org_id = getattr(assistant, "organization_id", None)
    if not KB_SERVER_URL or not KB_API_KEY:
        service_log.record(org_id, "retrieval", reason="configuration")
        raise ValueError("Knowledge Base connection is not configured for this organization")

    headers = {
        "Authorization": f"Bearer {KB_API_KEY}",
        "Content-Type": "application/json"
    }

    # Prepare the payload (same for all collections)
    payload = {
        "query_text": last_user_message,
        "top_k": top_k,
        "threshold": 0.0,
        "plugin_params": {}
    }

    # Dictionary to store all responses
    all_responses = {}

    try:
        # Query each collection
        for collection_id in collections:
            url = f"{KB_SERVER_URL}/collections/{collection_id}/query"

            try:
                # Make the request to the KB server
                response = requests.post(url, headers=headers, json=payload, timeout=KB_SERVER_TIMEOUT)

                logger.debug(f"Status Code: {response.status_code}")

                if response.status_code == 200:
                    # Parse the JSON response
                    raw_response = response.json()
                    # Store the response
                    all_responses[collection_id] = {
                        "status": "success",
                        "data": raw_response
                    }
                else:
                    error_text = response.text
                    if service_log.upstream_failure(response.status_code):
                        service_log.record(org_id, "retrieval", status=response.status_code)
                    logger.error("Knowledge base returned HTTP %s", response.status_code)
                    all_responses[collection_id] = {
                        "status": "error",
                        "error": f"Status code: {response.status_code}, Message: {error_text}"
                    }
            except Exception as collection_error:
                service_log.record(org_id, "retrieval", error=collection_error)
                error_msg = f"Error querying collection {collection_id}: {str(collection_error)}"
                logger.error("Knowledge base request failed (%s)", type(collection_error).__name__)
                all_responses[collection_id] = {
                    "status": "error",
                    "error": error_msg
                }

        sources = []
        contexts = []

        for cid, result in all_responses.items():
            status = result["status"]
            if status == "success":
                documents = result["data"].get("results", result["data"].get("documents", []))
                doc_count = len(documents)
                logger.info("Retrieved %d documents", doc_count)

                # Extract file_urls and create source URLs
                # Supports both legacy (file_url) and new (original_file_url, markdown_file_url) metadata
                for doc in documents:
                    if "metadata" in doc:
                        metadata = doc["metadata"]

                        # Determine the best source URL (prefer remote sources like YouTube with timestamps)
                        source_url = None
                        original_url = None
                        markdown_url = None
                        images_folder = None
                        remote_source_url = None

                        # Remote source URL (YouTube videos with timestamps, etc.)
                        # This takes priority as it contains the exact timestamp
                        if "source_url" in metadata:
                            remote_source_url = metadata["source_url"]

                        # Citation URL (external canonical URL for the source document)
                        citation_url = None
                        if "citation" in metadata:
                            citation_url = metadata["citation"]

                        # New metadata fields from markitdown_plus_ingest plugin
                        if "original_file_url" in metadata:
                            original_url = kb_file_url(KB_SERVER_URL, metadata['original_file_url'])
                        if "markdown_file_url" in metadata:
                            markdown_url = kb_file_url(KB_SERVER_URL, metadata['markdown_file_url'])
                        if "images_folder_url" in metadata:
                            images_folder = kb_file_url(KB_SERVER_URL, metadata['images_folder_url'])

                        # Legacy file_url field
                        if "file_url" in metadata:
                            source_url = kb_file_url(KB_SERVER_URL, metadata['file_url'])

                        # Priority: citation > remote_source_url (YouTube) > original_file_url > file_url
                        main_url = citation_url or remote_source_url or original_url or source_url

                        if main_url:
                            # For YouTube videos, use video_title if available, otherwise video_id
                            if "video_id" in metadata and metadata["video_id"]:
                                # Check if we have the full video title
                                if "video_title" in metadata and metadata["video_title"] and metadata["video_title"] != "Unknown":
                                    title = metadata["video_title"]
                                else:
                                    # Fallback to video_id format
                                    title = f"YouTube: {metadata['video_id']}"
                            else:
                                title = source_title(metadata)
                            
                            source_entry = {
                                "title": title,
                                "url": main_url,
                                "similarity": doc.get("similarity", 0)
                            }
                            # Include additional URLs from new plugins
                            if original_url:
                                source_entry["original_url"] = original_url
                            if markdown_url:
                                source_entry["markdown_url"] = markdown_url
                            if images_folder:
                                source_entry["images_folder"] = images_folder
                            # Include chunk metadata if available
                            if "chunk_index" in metadata:
                                source_entry["chunk_index"] = metadata["chunk_index"]
                            if "page" in metadata:
                                source_entry["page"] = metadata["page"]

                            sources.append(source_entry)

                    # Add the document content to contexts
                    if "data" in doc:
                        contexts.append(passage(doc))

        logger.info(f"Extracted {len(sources)} source URLs")

        # Combine contexts into a single string
        combined_context = "\n\n".join(contexts) if contexts else ""

        # Return all responses with sources
        return {
            "context": combined_context,
            "sources": sources,
            "assistant_data": assistant_dict,
            "raw_responses": all_responses
        }

    except Exception as e:
        error_message = f"Error in overall RAG process: {str(e)}"
        logger.error("Retrieval failed (%s)", type(e).__name__)
        return {
            "context": "",
            "error": error_message,
            "sources": [],
            "assistant_data": assistant_dict,
            "raw_responses": all_responses if all_responses else None
        }


PROMPT_TEMPLATES = {
    "en": "Passages from the knowledge base\n{context}\n\nQuestion\n{user_input}",
    "es": "Fragmentos de la base de conocimiento\n{context}\n\nPregunta\n{user_input}",
    "ca": "Fragments de la base de coneixement\n{context}\n\nPregunta\n{user_input}",
    "eu": "Ezagutza-baseko pasarteak\n{context}\n\nGaldera\n{user_input}",
}

AAC_DESCRIPTION = 'Only for assistants of an earlier LAMB. Queries selected knowledge bases using the last user message.'
