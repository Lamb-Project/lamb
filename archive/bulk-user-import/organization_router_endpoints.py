# The three bulk-import endpoints removed from backend/creator_interface/organization_router.py

@router.post(
    "/org-admin/users/bulk-import/validate",
    tags=["Organization Admin - Bulk Operations"],
    summary="Validate Bulk User Import File",
    description="""Validate a JSON file for bulk user import. Returns validation results 
    with detailed error information for each user.
    
    The JSON file should follow this structure:
    ```json
    {
      "version": "1.0",
      "users": [
        {
          "email": "user@example.com",
          "name": "User Name",
          "user_type": "creator",  // or "end_user"
          "enabled": false
        }
      ]
    }
    ```
    
    Maximum 500 users per file, maximum file size 5MB.
    
Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/users/bulk-import/validate' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-F 'file=@users_import.json'
```
    """,
    dependencies=[Depends(security)]
)
async def validate_bulk_user_import(
    request: Request, 
    file: UploadFile = File(...),
    org: Optional[str] = None
):
    """Validate bulk user import JSON file"""
    from .bulk_operations import validate_bulk_import_file
    
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        
        # Validate file extension
        if not file.filename.endswith('.json'):
            raise HTTPException(
                status_code=400,
                detail="Only JSON files are allowed"
            )
        
        # Validate and return results
        validation_result = await validate_bulk_import_file(
            file=file,
            organization_id=org_id,
            max_file_size_mb=5
        )
        
        logger.info(
            f"Bulk import validation by {admin_info['user_email']}: "
            f"{validation_result.get('summary', {}).get('total', 0)} users, "
            f"{validation_result.get('summary', {}).get('valid', 0)} valid"
        )
        
        return validation_result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error validating bulk import: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post(
    "/org-admin/users/bulk-import/execute",
    tags=["Organization Admin - Bulk Operations"],
    summary="Execute Bulk User Import",
    description="""Create multiple users from validated import data.
    
    Users are created with random secure passwords (admins should communicate
    these separately). Users can be created in disabled state and activated later.
    
    The operation continues on individual failures (partial success).
    
Example Request:
```bash
curl -X POST 'http://localhost:8000/creator/admin/org-admin/users/bulk-import/execute' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-H 'Content-Type: application/json' \\
-d '{
  "users": [
    {
      "email": "user1@example.com",
      "name": "User One",
      "user_type": "creator",
      "enabled": false
    }
  ]
}'
```
    """,
    dependencies=[Depends(security)]
)
async def execute_bulk_user_import(
    request: Request,
    import_data: BulkImportRequest,
    org: Optional[str] = None
):
    """Execute bulk user creation"""
    from .bulk_operations import BulkUserCreator, log_bulk_operation
    
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        admin_info = await verify_organization_admin_access(request, target_org_id)
        org_id = admin_info['organization_id']
        admin_user_id = admin_info['user_id']
        admin_email = admin_info['user_email']
        
        # Validate request
        if not import_data.users or len(import_data.users) == 0:
            raise HTTPException(status_code=400, detail="No users provided")
        
        if len(import_data.users) > 500:
            raise HTTPException(status_code=400, detail="Maximum 500 users per import")
        
        # Execute bulk creation
        creator = BulkUserCreator(
            organization_id=org_id,
            admin_user_id=admin_user_id,
            admin_email=admin_email
        )
        
        users_data = [user.dict() for user in import_data.users]
        result = await creator.create_users(users_data)
        
        # Log the operation
        log_id = log_bulk_operation(
            db_manager=db_manager,
            organization_id=org_id,
            admin_user_id=admin_user_id,
            admin_email=admin_email,
            operation_type='user_creation',
            total_count=result['summary']['total'],
            success_count=result['summary']['created'],
            failure_count=result['summary']['failed'],
            details={
                "filename": import_data.filename or "direct_api",
                "results": result['results']
            }
        )
        
        result['log_id'] = log_id
        
        logger.info(
            f"Bulk user creation by {admin_email}: "
            f"{result['summary']['created']} created, "
            f"{result['summary']['failed']} failed"
        )
        
        return result
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error executing bulk import: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get(
    "/org-admin/users/bulk-import/template",
    tags=["Organization Admin - Bulk Operations"],
    summary="Download Bulk Import Template",
    description="""Download a JSON template file with examples for bulk user import.
    
Example Request:
```bash
curl -X GET 'http://localhost:8000/creator/admin/org-admin/users/bulk-import/template' \\
-H 'Authorization: Bearer <org_admin_token>' \\
-o template.json
```
    """,
    dependencies=[Depends(security)]
)
async def download_bulk_import_template(request: Request, org: Optional[str] = None):
    """Download bulk import template"""
    from .bulk_operations import generate_import_template
    from fastapi.responses import JSONResponse
    
    try:
        # If org parameter is provided, get organization by slug
        target_org_id = None
        if org:
            target_organization = db_manager.get_organization_by_slug(org)
            if not target_organization:
                raise HTTPException(status_code=404, detail=f"Organization '{org}' not found")
            target_org_id = target_organization['id']
        
        await verify_organization_admin_access(request, target_org_id)
        
        template = generate_import_template()
        
        return JSONResponse(
            content=template,
            headers={
                "Content-Disposition": "attachment; filename=lamb_bulk_import_template.json"
            }
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating template: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))


