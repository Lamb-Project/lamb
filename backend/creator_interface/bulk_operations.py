"""
Bulk Operations Module for Organization Admins

Logging of bulk enable and disable operations. The bulk user import that also
lived here was dropped on 2026-12-01 (archive/bulk-user-import/).

Author: LAMB Development Team
Date: November 2025
"""

import logging
from typing import Dict, Optional

from backend.lamb.database_manager import LambDatabaseManager

logger = logging.getLogger(__name__)


def log_bulk_operation(
    db_manager: LambDatabaseManager,
    organization_id: int,
    admin_user_id: int,
    admin_email: str,
    operation_type: str,
    total_count: int,
    success_count: int,
    failure_count: int,
    details: Dict
) -> Optional[int]:
    """
    Log bulk operation to database
    
    Args:
        db_manager: Database manager instance
        organization_id: Organization ID
        admin_user_id: Admin user ID
        admin_email: Admin email
        operation_type: Type of operation (user_creation, user_activation, etc.)
        total_count: Total items processed
        success_count: Successful operations
        failure_count: Failed operations
        details: Additional details dict
    
    Returns:
        Log ID if successful, None if failed
    """
    try:
        log_id = db_manager.log_bulk_import(
            organization_id=organization_id,
            admin_user_id=admin_user_id,
            admin_email=admin_email,
            operation_type=operation_type,
            total_count=total_count,
            success_count=success_count,
            failure_count=failure_count,
            details=details
        )
        logger.info(f"Logged bulk operation {operation_type} with ID {log_id}")
        return log_id
    except Exception as e:
        logger.error(f"Failed to log bulk operation: {str(e)}", exc_info=True)
        return None

