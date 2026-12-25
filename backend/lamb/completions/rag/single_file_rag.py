import os
from typing import Dict, Any, List, Optional
from fastapi import HTTPException
from lamb.lamb_classes import Assistant
import json
import logging

# Set up logger
logger = logging.getLogger('lamb.completions.rag.single_file_rag')
logger.setLevel(logging.WARNING)

def rag_processor(
    messages: List[Dict[str, Any]],
    assistant: Assistant = None,
    request: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    A RAG processor that returns the content of a single file as context.
    The file path should be specified in the assistant's metadata field under 'file_path'.
    File references are owner-relative. New binary sources stay outside the static web root.
    """
    logger.debug(f"Starting single_file_rag processor with assistant: {assistant.id if assistant else 'None'}")

    if not assistant:
        logger.warning("No assistant provided")
        return {
            "context": "",
            "sources": []
        }

    try:
        # Parse the metadata to get the file path
        # Handle empty metadata
        if not assistant.metadata or assistant.metadata.strip() == '':
            logger.warning(f"Empty metadata for assistant {assistant.id if assistant else 'unknown'}")
            config = {}
        else:
            config = json.loads(assistant.metadata)

        file_path = config.get('file_path')

        if not file_path:
            logger.warning("No file_path found in metadata")
            return {
                "context": "",
                "sources": []
            }

        from lamb import reference_files
        if reference_files.private(file_path):
            return reference_files.context(file_path, assistant.owner, config)

        from lamb.uploaded_files import document_for_owner
        # Use the assistant owner, including shared/student execution.
        full_path = str(document_for_owner(file_path, assistant.owner))

        # Check if file exists
        if not os.path.exists(full_path):
            logger.error("The selected document is missing")
            return {
                "context": "",
                "error": f"File not found: {file_path}",
                "sources": []
            }

        # Log file stats
        file_stats = os.stat(full_path)
        logger.debug(f"File stats - size: {file_stats.st_size} bytes, last modified: {file_stats.st_mtime}")

        # Read the file content if it exists
        with open(full_path, 'r', encoding='utf-8') as file:
            content = file.read()
            logger.debug(f"Successfully read {len(content)} characters from file")

        from lamb.document_provenance import single_provenance
        provenance = single_provenance(file_path, content)
        return {
            "context": content,
            "sources": [{
                "source": file_path,
                "title": provenance.get("title", os.path.basename(file_path)),
                "url": provenance.get("source_url"),
                "moodle_provenance": provenance,
                "content": content,
                "score": 1.0
            }]
        }

    except json.JSONDecodeError:
        logger.error("Invalid file metadata")
        return {
            "context": "",
            "error": "Invalid metadata format",
            "sources": []
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Document retrieval failed (%s)", type(e).__name__)
        return {
            "context": "",
            "error": f"Error processing file: {str(e)}",
            "sources": []
        }

PROMPT_TEMPLATES = {
    "en": "File contents\n{context}\n\nQuestion\n{user_input}",
    "es": "Contenido del archivo\n{context}\n\nPregunta\n{user_input}",
    "ca": "Contingut del fitxer\n{context}\n\nPregunta\n{user_input}",
    "eu": "Fitxategiaren edukia\n{context}\n\nGaldera\n{user_input}",
}

AAC_DESCRIPTION = 'Only for assistants of an earlier LAMB. Loads the assistant owner’s selected single file as grounding context.'
