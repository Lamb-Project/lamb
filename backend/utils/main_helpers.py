from fastapi import HTTPException, status
import lamb.database_manager as db_manager
from lamb.logging_config import get_logger

logger = get_logger(__name__, component="API")


def helper_get_assistant_id(model: str):
    """
    Get the assistant ID from the model name.
    It can either be the assistant ID or the assistant name.
    """
    db = db_manager.LambDatabaseManager()
    logger.debug(f"Getting assistant ID for model: {model}")
    # Remove "lamb_assistant." prefix if present
    if model.startswith("lamb_assistant."):
        model = model[15:]  # Remove "lamb_assistant." prefix
    assistant = db.get_assistant_by_id(model)
    if assistant:
        return assistant.id
    else:
        # Remove "LAMB:" prefix if present
        if model.startswith("LAMB:"):
            model = model[5:]  # Remove first 5 characters ("LAMB:")
        assistant = db.get_assistant_by_name(model)
        if assistant: 
            return assistant.id
        else:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Assistant not found: {model}"
            )

def helper_get_all_assistants(filter_deleted: bool = False, filter_unpublished: bool = False):
    """
    Get all assistants from the database.
    If filter_deleted is True, it will exclude deleted assistants.
    If filter_unpublished is True, it will exclude unpublished assistants.
    """
    logger.debug(f"Getting all assistants with filter_deleted: {filter_deleted}, filter_unpublished: {filter_unpublished}")
    db = db_manager.LambDatabaseManager()
    assistants = db.get_list_of_assitants_id_and_name()
    
    if filter_deleted or filter_unpublished:
        unfiltered_assistants = assistants
        assistants = []
        for assistant in unfiltered_assistants:
            # Filter deleted assistants
            if filter_deleted and assistant.get("owner") == "deleted_assistant@owi.com":
                logger.debug(f"Excluding deleted assistant: {assistant.get('name')}")
                continue
            # Filter unpublished assistants
            if filter_unpublished and not assistant.get("published"):
                logger.debug(f"Excluding unpublished assistant: {assistant.get('name')}")
                continue
            assistants.append(assistant)
            logger.debug(f"Including assistant: {assistant.get('name')}, owner: {assistant.get('owner')}, published: {assistant.get('published')}")
    return assistants


