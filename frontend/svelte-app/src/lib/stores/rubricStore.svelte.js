/**
 * Svelte 5 Rubric Store with Runes
 * Manages rubric editing state with undo/redo functionality
 */

/**
 * @typedef {{ id: string, label: string, description: string, score: number }} Level
 * @typedef {{ id: string, name: string, description: string, weight: number, levels: Level[] }} Criterion
 * @typedef {Omit<Level, 'id'> & {id?: string}} NewLevel
 * @typedef {Omit<Criterion, 'id' | 'levels'> & {levels: NewLevel[], id?: string}} NewCriterion
 * @typedef {{subject?: string, gradeLevel?: string, modifiedAt?: string, [key: string]: unknown}} RubricMetadata
 * @typedef {{title: string, description: string, scoringType?: string, maxScore?: number, criteria: Criterion[], metadata: RubricMetadata}} EditableRubric
 */

/**
 * Criteria may have different level IDs, order and lengths. Equal scores are
 * legal too. Use the occurrence within each score to keep all cells visible.
 * @typedef {{key: string, label: string, score: number,
 *   cells: Array<Level | undefined>, removable: boolean}} LevelColumn
 * @param {Criterion[]} criteria
 * @returns {LevelColumn[]}
 */
export function rubricColumns(criteria) {
  /** @type {Map<string, LevelColumn>} */
  const columns = new Map();
  criteria.forEach((criterion, row) => {
    /** @type {Map<number, number>} */
    const seen = new Map();
    for (const cell of criterion.levels ?? []) {
      const occurrence = seen.get(cell.score) ?? 0;
      seen.set(cell.score, occurrence + 1);
      const key = cell.score + '/' + occurrence;
      let column = columns.get(key);
      if (!column) {
        column = { key, label: cell.label, score: cell.score, cells: [], removable: true };
        columns.set(key, column);
      }
      column.cells[row] = cell;
      if (criterion.levels.length <= 2) column.removable = false;
    }
  });
  return [...columns.values()];
}

class RubricStore {
  /** @type {EditableRubric | null} */
  #rubric = $state(null);
  /** @type {EditableRubric[]} */
  #history = $state([]);
  #historyIndex = $state(-1);
  #loading = $state(false);
  /** @type {string | null} */
  #error = $state(null);

  // Computed state
  get rubric() {
    return this.#rubric;
  }

  get history() {
    return this.#history;
  }

  get historyIndex() {
    return this.#historyIndex;
  }

  get canUndo() {
    return this.#historyIndex > 0;
  }

  get canRedo() {
    return this.#historyIndex < this.#history.length - 1;
  }

  get loading() {
    return this.#loading;
  }

  get error() {
    return this.#error;
  }

  /**
   * Load a rubric into the editor
   * @param {Object} rubric - The rubric data to load
   */
  loadRubric(rubric) {
    this.#rubric = JSON.parse(JSON.stringify(rubric)); // Deep copy

    // Ensure all criteria and levels have IDs
    if (this.#rubric?.criteria) {
      this.#rubric.criteria.forEach(criterion => {
        if (!criterion.id) {
          criterion.id = this.#generateId('criterion');
        }
        if (criterion.levels) {
          criterion.levels.forEach(level => {
            if (!level.id) {
              level.id = this.#generateId('level');
            }
          });
        }
      });
    }

    this.#history = [JSON.parse(JSON.stringify(this.#rubric))];
    this.#historyIndex = 0;
    this.#error = null;
  }

  /**
   * Update a cell in the rubric (criterion level description)
   * @param {string} criterionId - The criterion ID
   * @param {string} levelId - The level ID
   * @param {'description' | 'score' | 'label'} field - The field to update ('description', 'score', 'label')
   * @param {string | number} value - The new value
   */
  updateCell(criterionId, levelId, field, value) {
    if (!this.#rubric) return;

    const criteria = this.#rubric.criteria || [];
    const criterion = criteria.find(c => c.id === criterionId);
    if (!criterion) return;

    const levels = criterion.levels || [];
    const level = levels.find(l => l.id === levelId);
    if (!level) return;

    if (field === 'score') {
      if (level.score === Number(value)) return;
      level.score = Number(value);
    } else {
      if (level[field] === String(value)) return;
      level[field] = String(value);
    }
    this.#updateTimestamps();
  }

  /**
   * Update criterion properties
   * @param {string} criterionId - The criterion ID
   * @param {Object} updates - The updates to apply
   */
  updateCriterion(criterionId, updates) {
    if (!this.#rubric) return;

    const criteria = this.#rubric.criteria || [];
    const criterion = criteria.find(c => c.id === criterionId);
    if (!criterion) return;

    if (Object.entries(updates).every(([key, value]) => Reflect.get(criterion, key) === value)) return;
    Object.assign(criterion, updates);
    this.#updateTimestamps();
  }

  /**
   * Add a new criterion
   * @param {NewCriterion} criterion - The criterion to add
   */
  addCriterion(criterion) {
    if (!this.#rubric) return;

    if (!this.#rubric.criteria) {
      this.#rubric.criteria = [];
    }

    this.#rubric.criteria.push({
      ...criterion,
      id: this.#generateId('criterion'),
      levels: (criterion.levels ?? []).map(level => ({
        ...level,
        id: level.id || this.#generateId('level')
      }))
    });
    this.#updateTimestamps();
  }

  /**
   * Remove a criterion
   * @param {string} criterionId - The criterion ID to remove
   */
  removeCriterion(criterionId) {
    if (!this.#rubric) return;

    const criteria = this.#rubric.criteria || [];
    const index = criteria.findIndex(c => c.id === criterionId);
    if (index !== -1) {
      criteria.splice(index, 1);
      this.#updateTimestamps();
    }
  }

  /**
   * Add a new performance level to all criteria
   * @param {NewLevel} levelData - The level data to add
   */
  addLevel(levelData) {
    if (!this.#rubric) return;

    const criteria = this.#rubric.criteria || [];
    const levelId = this.#generateId('level');

    criteria.forEach(criterion => {
      if (!criterion.levels) {
        criterion.levels = [];
      }
      criterion.levels.push({
        ...levelData,
        id: levelId
      });
    });

    this.#updateTimestamps();
  }

  /**
   * Remove exactly the cells shown in this column, including zero scores.
   * Keep the validator's minimum of two levels in every affected criterion.
   * @param {string} key
   */
  removeLevel(key) {
    if (!this.#rubric) return;
    const criteria = this.#rubric.criteria;
    const column = rubricColumns(criteria).find(candidate => candidate.key === key);
    if (!column?.removable) return;
    criteria.forEach((criterion, row) => {
      const cell = column.cells[row];
      if (cell) criterion.levels = criterion.levels.filter(level => level.id !== cell.id);
    });
    this.#updateTimestamps();
  }

  /**
   * Add a performance level to a specific criterion
   * @param {string} criterionId - The criterion ID to add the level to
   * @param {NewLevel} levelData - The level data to add (score, label, description)
   */
  addLevelToCriterion(criterionId, levelData) {
    if (!this.#rubric) return;

    const criteria = this.#rubric.criteria || [];
    const criterion = criteria.find(c => c.id === criterionId);
    if (!criterion) return;

    if (!criterion.levels) {
      criterion.levels = [];
    }

    // Generate unique ID for the level
    const levelWithId = {
      ...levelData,
      id: this.#generateId('level')
    };

    criterion.levels.push(levelWithId);
    this.#updateTimestamps();
  }

  /**
   * Update rubric metadata
   * @param {Object} metadata - The metadata updates
   */
  updateMetadata(metadata) {
    if (!this.#rubric) return;

    if (!this.#rubric.metadata) {
      this.#rubric.metadata = {};
    }

    Object.assign(this.#rubric.metadata, metadata);
    this.#updateTimestamps();
  }

  /**
   * Update rubric basic properties
   * @param {Object} updates - The updates to apply
   */
  updateRubric(updates) {
    if (!this.#rubric) return;

    Object.assign(this.#rubric, updates);
    this.#updateTimestamps();
  }

  /**
   * Replace the entire rubric (used for AI modifications)
   * @param {Object} newRubric - The new rubric data
   */
  replaceRubric(newRubric) {
    this.#rubric = JSON.parse(JSON.stringify(newRubric)); // Deep copy
    this.#history = [];
    this.#historyIndex = -1;
    this.#error = null;
    this.#updateTimestamps();
  }

  /**
   * Toggle rubric visibility (for display purposes)
   * @param {boolean} isPublic - Whether rubric should be public
   */
  toggleVisibility(isPublic) {
    if (!this.#rubric) return;

    // This doesn't affect the rubric data itself, just a display flag
    // The actual visibility toggle happens via API call
    console.log('Toggling rubric visibility to:', isPublic);
  }

  /**
   * Undo the last change
   */
  undo() {
    if (!this.canUndo) return;

    this.#historyIndex--;
    this.#rubric = JSON.parse(JSON.stringify(this.#history[this.#historyIndex]));
    console.log('Undid change, history index:', this.#historyIndex);
  }

  /**
   * Redo a previously undone change
   */
  redo() {
    if (!this.canRedo) return;

    this.#historyIndex++;
    this.#rubric = JSON.parse(JSON.stringify(this.#history[this.#historyIndex]));
    console.log('Redid change, history index:', this.#historyIndex);
  }

  /**
   * Get changes summary between current and proposed rubric
   * @param {EditableRubric} proposedRubric - The proposed rubric to compare against
   * @returns {Object} Summary of changes
   */
  getChanges(proposedRubric) {
    if (!this.#rubric) return {};

    /** @type {{ criteria_added: string[], criteria_modified: string[], criteria_removed: string[], other_changes: string }} */
    const changes = {
      criteria_added: [],
      criteria_modified: [],
      criteria_removed: [],
      other_changes: ''
    };

    const currentCriteria = this.#rubric.criteria || [];
    const proposedCriteria = proposedRubric.criteria || [];

    // Check for added criteria
    proposedCriteria.forEach(pc => {
      const existing = currentCriteria.find(cc => cc.id === pc.id);
      if (!existing) {
        changes.criteria_added.push(pc.name);
      } else if (existing.name !== pc.name) {
        changes.criteria_modified.push(pc.name);
      }
    });

    // Check for removed criteria
    currentCriteria.forEach(cc => {
      const existing = proposedCriteria.find(pc => pc.id === cc.id);
      if (!existing) {
        changes.criteria_removed.push(cc.name);
      }
    });

    // Check for other changes
    const otherChanges = [];
    if (this.#rubric.title !== proposedRubric.title) {
      otherChanges.push('title');
    }
    if (this.#rubric.description !== proposedRubric.description) {
      otherChanges.push('description');
    }
    if (JSON.stringify(this.#rubric.metadata) !== JSON.stringify(proposedRubric.metadata)) {
      otherChanges.push('metadata');
    }

    if (otherChanges.length > 0) {
      changes.other_changes = `Modified: ${otherChanges.join(', ')}`;
    }

    return changes;
  }

  /**
   * Reset the store to empty state
   */
  reset() {
    console.log('Resetting rubric store');
    this.#rubric = null;
    this.#history = [];
    this.#historyIndex = -1;
    this.#loading = false;
    this.#error = null;
  }

  /**
   * Set loading state
   * @param {boolean} loading - Whether operation is in progress
   */
  setLoading(loading) {
    this.#loading = loading;
  }

  /**
   * Set error state
   * @param {string|null} error - Error message or null to clear
   */
  setError(error) {
    this.#error = error;
  }

  /**
   * Validate current rubric structure
   * @param {(key: string, fallback: string, values?: Record<string,number>) => string} [message]
   * @returns {{isValid: boolean, errors: string[]}}
   */
  validate(message = (_key, fallback) => fallback) {
    if (!this.#rubric) {
      return { isValid: false, errors: [message('unloaded', 'No rubric loaded')] };
    }

    const errors = [];

    // Required fields
    if (!this.#rubric.title?.trim()) {
      errors.push(message('titleRequired', 'Title is required'));
    }

    if (!this.#rubric.description?.trim()) {
      errors.push(message('descriptionRequired', 'Description is required'));
    }

    // Subject and grade level are optional - no validation needed

    const criteria = this.#rubric.criteria || [];
    if (criteria.length === 0) {
      errors.push(message('criterionRequired', 'At least one criterion is required'));
    }

    // Validate each criterion
    criteria.forEach((criterion, index) => {
      if (!criterion.name?.trim()) {
        errors.push(message('nameRequired', `Criterion ${index + 1}: Name is required`, {row: index + 1}));
      }

      if (!criterion.description?.trim()) {
        errors.push(message('describeRow', `Criterion ${index + 1}: Description is required`, {row: index + 1}));
      }

      if (!criterion.weight || criterion.weight <= 0) {
        errors.push(message('weightRequired', `Criterion ${index + 1}: Weight must be greater than 0`, {row: index + 1}));
      }

      const levels = criterion.levels || [];
      if (levels.length < 2) {
        errors.push(message('twoLevels', `Criterion ${index + 1}: At least 2 performance levels required`, {row: index + 1}));
      }

      levels.forEach((level, levelIndex) => {
        if (!level.label?.trim()) {
          errors.push(message('nameLevel', `Criterion ${index + 1}, Level ${levelIndex + 1}: Label is required`, {row: index + 1, level: levelIndex + 1}));
        }

        if (!level.description?.trim()) {
          errors.push(message('describeLevel', `Criterion ${index + 1}, Level ${levelIndex + 1}: Description is required`, {row: index + 1, level: levelIndex + 1}));
        }
      });
    });

    return {
      isValid: errors.length === 0,
      errors
    };
  }

  /**
   * Get the current rubric data for saving
   * @returns {EditableRubric|null} The current rubric data
   */
  getRubricData() {
    return this.#rubric ? JSON.parse(JSON.stringify(this.#rubric)) : null;
  }

  // Private methods

  /**
   * Save current state to history
   */
  #saveToHistory() {
    if (!this.#rubric) return;

    // Remove any history after current index (for when we're not at the end)
    this.#history = this.#history.slice(0, this.#historyIndex + 1);

    // Add current state to history
    this.#history.push(JSON.parse(JSON.stringify(this.#rubric)));

    // Limit history to 50 entries
    if (this.#history.length > 50) {
      this.#history.shift();
    } else {
      this.#historyIndex++;
    }
  }

  /**
   * Update timestamps in rubric metadata
   */
  #updateTimestamps() {
    if (!this.#rubric) return;

    if (!this.#rubric.metadata) {
      this.#rubric.metadata = {};
    }

    this.#rubric.metadata.modifiedAt = new Date().toISOString();
    // The initial state is already in history. Snapshot successful edits
    // afterwards so undo and redo each advance by exactly one edit.
    this.#saveToHistory();
  }

  /**
   * Generate a unique ID with prefix
   * @param {string} prefix - The prefix for the ID
   * @returns {string} Unique ID
   */
  #generateId(prefix) {
    const timestamp = Date.now();
    const random = Math.random().toString(36).substring(2, 8);
    return `${prefix}_${timestamp}_${random}`;
  }
}

// Create and export the store instance
export const rubricStore = new RubricStore();
