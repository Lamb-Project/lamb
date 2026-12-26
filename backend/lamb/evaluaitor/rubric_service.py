"""
Rubric Service - Business Logic Layer
Contains reusable functions for rubric operations, separate from HTTP endpoints.
"""

import json
import uuid
from fractions import Fraction
from typing import Dict, List, Optional, Any
from datetime import datetime

from .rubric_database import RubricDatabaseManager
from .rubric_validator import RubricValidator
from ..creation_request import digest
from lamb.logging_config import get_logger

# Set up logger
logger = get_logger(__name__, component="EVALUATOR")


# Helper functions

def ensure_criterion_ids(criteria: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Ensure all criteria and levels have unique IDs.
    A missing ID comes from the content, so repeating a request gives the same IDs.
    
    Args:
        criteria: List of criterion dictionaries
        
    Returns:
        List of criteria with IDs assigned
    """
    def new_id(kind, place, content, taken):
        attempt = 0
        while (value := f"{kind}_{digest([place, attempt, content])[:16]}") in taken:
            attempt += 1
        taken.add(value)
        return value

    def used(items):
        return {item['id'] for item in items if isinstance(item, dict) and isinstance(item.get('id'), str)}

    criterion_ids = used(criteria)
    for i, criterion in enumerate(criteria):
        # Ensure criterion has an ID
        if 'id' not in criterion or not criterion['id']:
            criterion['id'] = new_id('criterion', i, criterion, criterion_ids)
        
        # Ensure levels have IDs
        if 'levels' in criterion and isinstance(criterion['levels'], list):
            level_ids = used(criterion['levels'])
            for j, level in enumerate(criterion['levels']):
                if 'id' not in level or not level['id']:
                    level['id'] = new_id('level', [i, j], level, level_ids)
    
    return criteria


def get_user_organization(user: Dict[str, Any]) -> Dict[str, Any]:
    """Get user's organization"""
    from ..database_manager import LambDatabaseManager
    db = LambDatabaseManager()

    # For MVP: if user has organization_id, use it; otherwise use system org
    if user.get('organization_id'):
        org = db.get_organization_by_id(user['organization_id'])
    else:
        # Use system organization
        org = db.get_organization_by_slug('lamb')  # Assuming 'lamb' is the system org slug

    if not org:
        # For MVP: return a mock organization if none found
        logger.warning(f"No organization found for user {user['id']}, using mock org")
        org = {
            'id': 1,
            'slug': 'lamb',
            'name': 'LAMB System Organization',
            'is_system': True,
            'status': 'active',
            'config': {}
        }

    return org


# Business Logic Functions

def prepare_new_rubric(title: str, description: str, metadata: Dict[str, Any],
                       criteria: List[Dict[str, Any]], scoring_type: str, max_score: float) -> Dict[str, Any]:
    """Build and check the same new rubric for a plan preview and for the Creator write."""
    for position, criterion in enumerate(criteria):
        if not isinstance(criterion, dict):
            raise ValueError(f"Criterion {position} must be a JSON object")
        levels = criterion.get("levels")
        if isinstance(levels, list) and not all(isinstance(level, dict) for level in levels):
            raise ValueError(f"Criterion {position} levels must be JSON objects")
    # Prepare full rubric data
    now = datetime.now().isoformat()

    # Ensure criteria have IDs (auto-generate if missing)
    criteria_with_ids = ensure_criterion_ids(criteria)

    full_rubric_data = {
        "rubricId": title.lower().replace(" ", "-") + "-" + str(int(datetime.now().timestamp())),
        "title": title,
        "description": description,
        "metadata": {
            **metadata,
            "createdAt": now,
            "modifiedAt": now
        },
        "criteria": criteria_with_ids,
        "scoringType": scoring_type,
        "maxScore": max_score
    }

    # Validate rubric structure
    is_valid, error_msg = RubricValidator.validate_rubric_structure(full_rubric_data)
    if not is_valid:
        raise ValueError(f"Invalid rubric structure: {error_msg}")
    return full_rubric_data


def create_rubric_logic(
    title: str,
    description: str,
    metadata: Dict[str, Any],
    criteria: List[Dict[str, Any]],
    scoring_type: str,
    max_score: float,
    user_email: str,
    organization_id: int, *, creation=None
) -> Dict[str, Any]:
    """
    Create a new rubric
    
    Args:
        title: Rubric title
        description: Rubric description
        metadata: Additional metadata (subject, gradeLevel, etc.)
        criteria: List of criteria with levels
        scoring_type: Type of scoring (points, percentage, etc.)
        max_score: Maximum score
        user_email: Owner's email
        organization_id: Organization ID
        
    Returns:
        Created rubric data with success flag
        
    Raises:
        ValueError: If validation fails
    """
    try:
        db_manager = RubricDatabaseManager()
        
        full_rubric_data = prepare_new_rubric(title, description, metadata, criteria, scoring_type, max_score)

        # Create rubric
        result = db_manager.create_rubric(
            **({'creation': creation} if creation else {}),
            rubric_data=full_rubric_data,
            owner_email=user_email,
            organization_id=organization_id
        )

        return {
            "success": True,
            "rubric": result
        }

    except Exception as e:
        logger.error(f"Error creating rubric: {e}")
        raise


def update_rubric_logic(
    rubric_id: str,
    title: str,
    description: str,
    metadata: Dict[str, Any],
    criteria: List[Dict[str, Any]],
    scoring_type: str,
    max_score: float,
    user_email: str,
    expected_revision: str | None = None,
) -> Dict[str, Any]:
    """
    Update an existing rubric
    
    Args:
        rubric_id: Rubric ID
        title: Rubric title
        description: Rubric description
        metadata: Additional metadata
        criteria: List of criteria with levels
        scoring_type: Type of scoring
        max_score: Maximum score
        user_email: Owner's email
        
    Returns:
        Updated rubric data
        
    Raises:
        ValueError: If validation fails
    """
    try:
        db_manager = RubricDatabaseManager()
        
        # Ensure criteria have IDs (auto-generate if missing)
        criteria_with_ids = ensure_criterion_ids(criteria)
        
        # Prepare full rubric data with updated timestamp
        full_rubric_data = {
            "rubricId": rubric_id,
            "title": title,
            "description": description,
            "metadata": {
                **metadata,
                "modifiedAt": datetime.now().isoformat()
            },
            "criteria": criteria_with_ids,
            "scoringType": scoring_type,
            "maxScore": max_score
        }

        # Validate rubric structure
        is_valid, error_msg = RubricValidator.validate_rubric_structure(full_rubric_data)
        if not is_valid:
            raise ValueError(f"Invalid rubric structure: {error_msg}")

        # Update rubric
        result = db_manager.update_rubric(
            rubric_id=rubric_id,
            rubric_data=full_rubric_data,
            owner_email=user_email,
            expected_revision=expected_revision,
        )

        return result

    except Exception as e:
        logger.error(f"Error updating rubric {rubric_id}: {e}")
        raise


def get_rubric_logic(rubric_id: str, user_email: str) -> Dict[str, Any]:
    """
    Get a specific rubric by ID
    
    Args:
        rubric_id: Rubric ID
        user_email: User's email for access control
        
    Returns:
        Rubric data
        
    Raises:
        ValueError: If rubric not found
    """
    try:
        db_manager = RubricDatabaseManager()
        
        rubric = db_manager.get_rubric_by_id(rubric_id, user_email)

        if not rubric:
            raise ValueError("Rubric not found or access denied")

        return rubric

    except Exception as e:
        logger.error(f"Error getting rubric {rubric_id}: {e}")
        raise


def _rubric_page(scope, limit, offset, subject, grade_level, search, is_shared, sort_by, sort_order, page_info):
    from lamb.list_query import page_data

    filters = {"subject": subject, "grade_level": grade_level, "search": search}
    rubrics, total = RubricDatabaseManager().rubric_page(
        **scope, limit=limit, offset=offset, filters={**filters, "is_public": is_shared},
        sort_by=sort_by, sort_order=sort_order
    )
    if page_info:
        filters["is_shared"] = is_shared
        field = sort_by or ("showcase_then_updated_at" if "organization_id" in scope else "updated_at")
        return page_data(rubrics, total, limit, offset, filters, field, sort_order)
    return {"rubrics": rubrics, "total": total, "limit": limit, "offset": offset}


def accessible_rubrics(user_email: str, organization_id: int, *, limit: int, search: Optional[str],
                       offset=0, sort_by="updated_at", sort_order="desc", page_info=False, selected_id=None,
                       include_organization=True):
    """Assistant picker, with a compact combined page for new clients."""
    from lamb.list_query import page_data

    db = RubricDatabaseManager()
    if page_info:
        rows, total, selected = db.picker_page(
            user_email, organization_id, limit=limit, offset=offset, search=search, selected_id=selected_id,
            sort_by=sort_by, sort_order=sort_order, include_organization=include_organization
        )
        result = page_data(rows, total, limit, offset, {"search": search}, sort_by, sort_order)
        return {**result, "selected": selected}

    # Older clients expect full records, up to limit per source and owned first.
    owned, _ = db.rubric_page(owner_email=user_email, limit=limit, filters={"search": search})
    shared = []
    if include_organization:
        shared, _ = db.rubric_page(organization_id=organization_id, include_system_org=False,
                                   limit=limit, filters={"search": search})
    seen, rubrics = set(), []
    for row in owned + shared:
        if row["rubric_id"] not in seen:
            seen.add(row["rubric_id"])
            rubrics.append({**row, "is_mine": row["owner_email"] == user_email})
    return {"rubrics": rubrics, "total": len(rubrics)}


def list_rubrics_logic(
    user_email: str, limit: int = 10, offset: int = 0, subject: Optional[str] = None,
    grade_level: Optional[str] = None, search: Optional[str] = None, *,
    is_shared: Optional[bool] = None, sort_by: Optional[str] = None, sort_order: str = "desc",
    page_info: bool = False
) -> Dict[str, Any]:
    """List my rubrics, including private ones."""
    return _rubric_page({"owner_email": user_email}, limit, offset, subject, grade_level, search,
                        is_shared, sort_by, sort_order, page_info)


def list_public_rubrics_logic(
    organization_id: int, limit: int = 10, offset: int = 0, subject: Optional[str] = None,
    grade_level: Optional[str] = None, search: Optional[str] = None, *,
    is_shared: Optional[bool] = None, sort_by: Optional[str] = None, sort_order: str = "desc",
    page_info: bool = False, include_organization: bool = True
) -> Dict[str, Any]:
    """List public templates from the organization and system gallery."""
    scope = {"organization_id": organization_id, "include_organization": include_organization}
    return _rubric_page(scope, limit, offset, subject, grade_level, search, is_shared, sort_by, sort_order, page_info)


def delete_rubric_logic(rubric_id: str, user_email: str) -> bool:
    """
    Delete a rubric
    
    Args:
        rubric_id: Rubric ID
        user_email: Owner's email
        
    Returns:
        True if successful
        
    Raises:
        ValueError: If rubric not found
    """
    try:
        db_manager = RubricDatabaseManager()
        
        success = db_manager.delete_rubric(
            rubric_id=rubric_id,
            owner_email=user_email
        )

        if not success:
            raise ValueError("Rubric not found or access denied")

        return True

    except Exception as e:
        logger.error(f"Error deleting rubric {rubric_id}: {e}")
        raise


def duplicate_rubric_logic(rubric_id: str, user_email: str, organization_id: int, *, creation=None) -> Dict[str, Any]:
    """
    Duplicate a rubric as template
    
    Args:
        rubric_id: Source rubric ID
        user_email: New owner's email
        organization_id: User's organization ID
        
    Returns:
        New rubric data with success flag
        
    Raises:
        ValueError: If source rubric not found
    """
    try:
        db_manager = RubricDatabaseManager()
        
        repeated = db_manager.repeated_copy(creation, user_email) if creation else None
        if repeated:
            return {"success": True, "rubric": repeated}

        # Verify user can access the source rubric
        source_rubric = db_manager.get_rubric_by_id(rubric_id, user_email)
        if not source_rubric:
            raise ValueError("Source rubric not found or access denied")

        # Create duplicate
        new_rubric = db_manager.duplicate_rubric(
            **({'creation': creation} if creation else {}),
            rubric_id=rubric_id,
            new_owner_email=user_email
        )

        return {
            "success": True,
            "rubric": new_rubric
        }

    except Exception as e:
        logger.error(f"Error duplicating rubric {rubric_id}: {e}")
        raise


def update_rubric_visibility_logic(rubric_id: str, is_public: bool, user_email: str, user_id: int) -> Dict[str, bool]:
    """
    Update rubric visibility (public/private)
    
    Args:
        rubric_id: Rubric ID
        is_public: True to make public, False to make private
        user_email: Owner's email
        user_id: User ID for organization check
        
    Returns:
        Success status and new visibility
        
    Raises:
        ValueError: If rubric not found or sharing not enabled
    """
    try:
        db_manager = RubricDatabaseManager()
        
        # Check if sharing is enabled for the user's organization (only when making public, not private)
        if is_public:
            from ..database_manager import LambDatabaseManager
            lamb_db = LambDatabaseManager()
            org = lamb_db.get_user_organization(user_id)
            if org:
                config = org.get('config', {})
                features = config.get('features', {})
                sharing_enabled = features.get('sharing_enabled', True)
                
                if not sharing_enabled:
                    raise ValueError("Sharing is not enabled for your organization")
        
        # Update visibility
        success = db_manager.toggle_rubric_visibility(
            rubric_id=rubric_id,
            is_public=is_public,
            owner_email=user_email
        )

        if not success:
            raise ValueError("Rubric not found or access denied")

        return {"success": True, "is_public": is_public}

    except Exception as e:
        logger.error(f"Error updating rubric visibility {rubric_id}: {e}")
        raise


def import_rubric_logic(
    file_content: bytes,
    filename: str,
    user_email: str,
    organization_id: int, *, creation=None
) -> Dict[str, Any]:
    """
    Import rubric from JSON file
    
    Args:
        file_content: File content as bytes
        filename: Original filename
        user_email: Owner's email
        organization_id: User's organization ID
        
    Returns:
        Imported rubric data with success flag
        
    Raises:
        ValueError: If file format is invalid
    """
    try:
        # Validate file type
        if not filename.endswith('.json'):
            raise ValueError("Only JSON files are supported")

        # Read file content
        rubric_json = file_content.decode('utf-8')

        # Validate and parse rubric
        is_valid, rubric_data, error_msg = RubricValidator.validate_imported_rubric(rubric_json)
        if not is_valid:
            raise ValueError(f"Invalid rubric format: {error_msg}")

        # Sanitize data
        rubric_data = RubricValidator.sanitize_rubric_data(rubric_data)

        # Create rubric with new ID and ownership
        rubric_data['rubricId'] = str(uuid.uuid4())
        rubric_data['metadata']['createdAt'] = datetime.now().isoformat()
        rubric_data['metadata']['modifiedAt'] = datetime.now().isoformat()

        # Create rubric (private by default)
        db_manager = RubricDatabaseManager()
        result = db_manager.create_rubric(
            **({'creation': creation} if creation else {}),
            rubric_data=rubric_data,
            owner_email=user_email,
            organization_id=organization_id,
            is_public=False
        )

        return {
            "success": True,
            "rubric": result,
            "message": "Rubric imported successfully"
        }

    except Exception as e:
        logger.error(f"Error importing rubric: {e}")
        raise


def export_rubric_json_logic(rubric_id: str, user_email: str) -> tuple[Dict[str, Any], str]:
    """
    Export rubric as JSON
    
    Args:
        rubric_id: Rubric ID
        user_email: User's email for access control
        
    Returns:
        Tuple of (rubric_data_dict, filename)
        
    Raises:
        ValueError: If rubric not found
    """
    try:
        db_manager = RubricDatabaseManager()
        
        # Get rubric
        rubric = db_manager.get_rubric_by_id(rubric_id, user_email)
        if not rubric:
            raise ValueError("Rubric not found or access denied")

        # Prepare filename
        title_slug = rubric['title'].lower().replace(' ', '-').replace('/', '-')
        timestamp = datetime.now().strftime("%Y%m%d")
        filename = f"{title_slug}-{timestamp}.json"

        return (rubric['rubric_data'], filename)

    except Exception as e:
        logger.error(f"Error exporting rubric {rubric_id} as JSON: {e}")
        raise


def export_rubric_markdown_logic(rubric_id: str, user_email: str) -> tuple[str, str]:
    """
    Export rubric as Markdown document
    
    Args:
        rubric_id: Rubric ID
        user_email: User's email for access control
        
    Returns:
        Tuple of (markdown_content, filename)
        
    Raises:
        ValueError: If rubric not found
    """
    try:
        db_manager = RubricDatabaseManager()
        
        # Get rubric
        rubric = db_manager.get_rubric_by_id(rubric_id, user_email)
        if not rubric:
            raise ValueError("Rubric not found or access denied")

        # Generate Markdown content
        markdown_content = generate_rubric_markdown(rubric['rubric_data'])

        # Prepare filename
        title_slug = rubric['title'].lower().replace(' ', '-').replace('/', '-')
        timestamp = datetime.now().strftime("%Y%m%d")
        filename = f"{title_slug}-{timestamp}.md"

        return (markdown_content, filename)

    except Exception as e:
        logger.error(f"Error exporting rubric {rubric_id} as markdown: {e}")
        raise


def generate_rubric_markdown(rubric_data: Dict[str, Any]) -> str:
    """
    Generate Markdown representation of a rubric
    
    Args:
        rubric_data: Rubric JSON data
        
    Returns:
        Markdown string
    """
    lines = []

    # Header
    lines.append(f"# {rubric_data['title']}")
    lines.append("")

    # Description
    if rubric_data.get('description'):
        lines.append(f"**Description:** {rubric_data['description']}")
        lines.append("")

    # Metadata
    metadata = rubric_data.get('metadata', {})
    if metadata.get('subject'):
        lines.append(f"**Subject:** {metadata['subject']}")
    if metadata.get('gradeLevel'):
        lines.append(f"**Grade Level:** {metadata['gradeLevel']}")
    lines.append(f"**Scoring Type:** {rubric_data.get('scoringType', 'points')}")
    lines.append(f"**Maximum Score:** {rubric_data.get('maxScore', 'N/A')}")
    lines.append("")

    lines.append("---")
    lines.append("")

    # Criteria table
    lines.append("## Criteria and Performance Levels")
    lines.append("")

    criteria = rubric_data.get('criteria', [])
    if not criteria:
        lines.append("*No criteria defined*")
        return "\n".join(lines)

    # Get all unique level labels/scores from first criterion
    if criteria:
        first_criterion = criteria[0]
        levels = first_criterion.get('levels', [])

        # Table header
        header_parts = ["Criterion"]
        header_parts.extend([f"{level.get('label', '')} ({level.get('score', '')})" for level in levels])

        lines.append("| " + " | ".join(header_parts) + " |")
        lines.append("| " + " | ".join(["---"] * len(header_parts)) + " |")

        # Table rows (one row per criterion)
        for criterion in criteria:
            row_parts = [criterion.get('name', '')]
            for level in criterion.get('levels', []):
                row_parts.append(level.get('description', ''))
            lines.append("| " + " | ".join(row_parts) + " |")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"*Generated on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")

    return "\n".join(lines)


_POINTS_FORMULA = "points = (level_score / criterion_maximum) × (weight / 100) × maxScore"
_POINTS_RULE = (
    "Use the selected level's weighted points for each criterion. Add those points once. "
    "Each criterion has its own highest level score. The points already include the weight. "
    "Keep fractions exact until the total. A scale with no positive maximum contributes zero "
    "and should be flagged for teacher review."
)


def _criterion_points(criterion, max_score):
    """Provide the model exact contributions, even when criteria use different scales."""
    scores = [level.get('score', 0) for level in criterion.get('levels', [])]
    maximum = max(scores, default=0)
    available = Fraction(str(max_score)) * Fraction(str(criterion.get('weight', 0))) / 100
    levels = []
    for score in scores:
        points = available * Fraction(str(score)) / Fraction(str(maximum)) if maximum > 0 else Fraction(0)
        # Prefer readable decimals. Keep an exact fraction for repeating values.
        short = format(float(points), '.12g')
        levels.append({'score': score, 'points': short if Fraction(short) == points else str(points)})
    return {'name': criterion.get('name', 'Unnamed'), 'maximum': maximum, 'levels': levels}


def generate_rubric_evaluation_markdown(rubric_data: Dict[str, Any]) -> str:
    """
    Generate Markdown representation of a rubric optimized for LLM evaluation context.
    Includes scoring instructions, formulas, and expected output format.
    
    This format is specifically designed to help an LLM understand how to:
    - Interpret performance levels and their score values
    - Apply criterion weights (percentages)
    - Calculate the final weighted score
    - Structure its evaluation output
    
    Args:
        rubric_data: Rubric JSON data
        
    Returns:
        Markdown string with evaluation instructions
    """
    lines = []
    
    # Extract key values
    title = rubric_data.get('title', 'Untitled Rubric')
    description = rubric_data.get('description', '')
    metadata = rubric_data.get('metadata', {})
    scoring_type = rubric_data.get('scoringType', 'points')
    max_score = rubric_data.get('maxScore', 10)
    criteria = rubric_data.get('criteria', [])
    
    # Header
    lines.append(f"# EVALUATION RUBRIC: {title}")
    lines.append("")
    
    # Context
    if description:
        lines.append(f"**Purpose:** {description}")
        lines.append("")
    
    if metadata.get('subject') or metadata.get('gradeLevel'):
        context_parts = []
        if metadata.get('subject'):
            context_parts.append(f"Subject: {metadata['subject']}")
        if metadata.get('gradeLevel'):
            context_parts.append(f"Grade Level: {metadata['gradeLevel']}")
        lines.append(" | ".join(context_parts))
        lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # SCORING INSTRUCTIONS SECTION
    lines.append("## SCORING INSTRUCTIONS")
    lines.append("")
    lines.append("You are evaluating student work using this rubric. Follow these steps:")
    lines.append("")
    
    # Step 1: Evaluate criteria
    lines.append("### Step 1: Evaluate Each Criterion")
    lines.append("")
    lines.append("Select the level that best matches the work for each criterion. Use its own labels and scores.")
    lines.append("")

    # Step 2: Weights
    lines.append("### Step 2: Apply Weights")
    lines.append("")
    lines.append("Each criterion has a **weight** expressed as a percentage. All weights sum to 100%.")
    lines.append("The weight indicates the relative importance of each criterion in the final score.")
    lines.append("")
    
    # Step 3: Calculate
    lines.append("### Step 3: Calculate Final Score")
    lines.append("")
    lines.append(_POINTS_RULE)
    lines.append("")
    lines.append(_POINTS_FORMULA)
    lines.append("")

    lines.append(f"**Maximum possible score: {max_score}** (Scoring type: {scoring_type})")
    lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # CRITERIA OVERVIEW TABLE
    lines.append("## CRITERIA OVERVIEW")
    lines.append("")
    lines.append("| Criterion | Weight (%) | What it Evaluates |")
    lines.append("|-----------|------------|-------------------|")
    
    for criterion in criteria:
        name = criterion.get('name', 'Unnamed')
        weight = criterion.get('weight', 0)
        desc = criterion.get('description', '')
        lines.append(f"| {name} | {weight}% | {desc} |")
    
    lines.append("")
    lines.append("---")
    lines.append("")
    
    # DETAILED PERFORMANCE LEVELS
    lines.append("## PERFORMANCE LEVELS BY CRITERION")
    lines.append("")
    
    for i, criterion in enumerate(criteria, 1):
        name = criterion.get('name', 'Unnamed')
        weight = criterion.get('weight', 0)
        desc = criterion.get('description', '')
        
        lines.append(f"### {i}. {name}")
        lines.append(f"**Weight: {weight}%**. {desc}")
        lines.append("")
        lines.append("| Score | Weighted points | Level | Description |")
        lines.append("|-------|-----------------|-------|-------------|")
        table = _criterion_points(criterion, max_score)
        rows = zip(criterion.get('levels', []), table['levels'])
        for level, row in sorted(rows, key=lambda pair: pair[1]['score'], reverse=True):
            label = level.get('label', '')
            level_desc = level.get('description', '')
            lines.append(f"| {row['score']} | {row['points']} | {label} | {level_desc} |")
        lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # EXPECTED OUTPUT FORMAT
    lines.append("## EXPECTED OUTPUT FORMAT")
    lines.append("")
    lines.append("Structure your evaluation as follows:")
    lines.append("")
    lines.append("### Criterion Evaluations")
    lines.append("For each criterion, provide:")
    lines.append("- **[Criterion Name]**: [Selected Level Label] (Score: [level score]/[criterion maximum])")
    lines.append("- **Justification**: Brief explanation referencing specific aspects of the student work")
    lines.append("")
    lines.append("### Score Calculation")
    lines.append("Show your calculation:")
    lines.append("```")
    for criterion in criteria:
        name = criterion.get('name', 'Criterion')
        lines.append(f"- {name}: [weighted points from the selected level]")
    lines.append(f"- TOTAL: [sum] / {max_score}")
    lines.append("```")
    lines.append("")
    lines.append("### Overall Feedback")
    lines.append("Provide constructive feedback highlighting strengths and areas for improvement.")
    lines.append("")
    
    return "\n".join(lines)


def generate_rubric_evaluation_json(rubric_data: Dict[str, Any]) -> str:
    """
    Generate JSON representation of a rubric optimized for LLM evaluation context.
    Wraps the rubric data with scoring instructions and expected output format.
    
    This format is specifically designed to help an LLM understand how to:
    - Interpret performance levels and their score values
    - Apply criterion weights (percentages)
    - Calculate the final weighted score
    - Structure its evaluation output
    
    Args:
        rubric_data: Rubric JSON data
        
    Returns:
        JSON string with evaluation instructions wrapper
    """
    # Extract key values
    max_score = rubric_data.get('maxScore', 10)
    scoring_type = rubric_data.get('scoringType', 'points')
    criteria = rubric_data.get('criteria', [])
    
    # Build the evaluation context wrapper
    evaluation_context = {
        "evaluation_instructions": {
            "purpose": "Use this rubric to evaluate student work. For each criterion, select the performance level that best matches the student's work based on the level descriptions.",
            "scoring_system": {
                "criterion_points": [_criterion_points(c, max_score) for c in criteria],
                "level_score_meaning": "Use each criterion's own labels and scores in the rubric.",
                "weights": {
                    "meaning": "Each criterion has a weight expressed as a percentage. Weights indicate relative importance and sum to 100%.",
                    "sum_to": 100
                },
                "formula": {
                    "description": _POINTS_RULE,
                    "formula": _POINTS_FORMULA
                },
                "max_score": max_score,
                "scoring_type": scoring_type
            },
            "expected_output": {
                "format": "structured evaluation",
                "required_sections": [
                    {
                        "name": "criterion_evaluations",
                        "description": "For each criterion: selected level label, score value, and justification"
                    },
                    {
                        "name": "score_calculation", 
                        "description": "Show the math: each criterion's contribution and the total"
                    },
                    {
                        "name": "total_score",
                        "description": f"Final calculated score out of {max_score}"
                    },
                    {
                        "name": "overall_feedback",
                        "description": "Constructive feedback highlighting strengths and areas for improvement"
                    }
                ]
            }
        },
        "rubric": rubric_data
    }
    
    return json.dumps(evaluation_context, indent=2, ensure_ascii=False)

