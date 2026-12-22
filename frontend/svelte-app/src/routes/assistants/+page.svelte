<script>
    import { assistantTab } from '$lib/session/assistantTab';
    import { activeToken, teamMember, workspace } from '$lib/session/team';
    import { teamText } from '$lib/utils/teams';
    import { showSession, sidebarBusy } from '$lib/stores/aacStore.svelte';
    import AssistantsList from '$lib/components/AssistantsList.svelte';
    import AssistantAvailability from '$lib/components/AssistantAvailability.svelte';
    import PublicationMeter from '$lib/components/PublicationMeter.svelte';
    import { publicationUsage } from '$lib/services/publicationQuotas';
    import AssistantForm from '$lib/components/assistants/AssistantForm.svelte'; 
    import AssistantSharingModal from '$lib/components/assistants/AssistantSharingModal.svelte';
    import ChatInterface from '$lib/components/ChatInterface.svelte';
    import ActivityAnalysis from '$lib/components/analytics/ActivityAnalysis.svelte';
    import ChatAnalytics from '$lib/components/analytics/ChatAnalytics.svelte';
    import { _, locale } from '$lib/i18n';
    import { isKbBasedRag } from '$lib/utils/ragProcessorHelpers.js';
    import { user } from '$lib/stores/userStore';
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte'; // Generic confirmation modal
    import NotificationModal from '$lib/components/modals/NotificationModal.svelte';
    import { onMount, onDestroy } from 'svelte';
    import { page } from '$app/stores'; // Import page store to read URL params
    import { getAssistantById, createAssistant, deleteAssistant, setAssistantPublishStatus } from '$lib/services/assistantService'; // Import service
    import { getKnowledgeBases } from '$lib/services/knowledgeBaseService'; // <<< Import KB service
    import { fetchRubricMarkdown } from '$lib/services/rubricService'; // <<< Import rubric service
    import { goto } from '$app/navigation'; // <<< Add import for goto
    import { base } from '$app/paths'; // <<< Add import for base path
    import { writable } from 'svelte/store'; // Import from svelte/store instead of type import
    import { getConfig } from '$lib/config';
    import { permission, readShares } from '$lib/services/assistantSharing.js';
    import { browser } from '$app/environment'; // <<< Import browser
    import { formatDateForTable } from '$lib/utils/dateHelpers'; // Import date formatting utility
    import Pagination from '$lib/components/common/Pagination.svelte';
    import FilterBar from '$lib/components/common/FilterBar.svelte';
    import { processListData } from '$lib/utils/listHelpers';
    import { getAssistantMetadataObject, normalizeAssistantData } from '$lib/utils/assistantData';
    import PromptTemplatesContent from '$lib/components/promptTemplates/PromptTemplatesContent.svelte';
    import AacTerminal from '$lib/components/aac/AacTerminal.svelte';
    import AssistantTests from '$lib/components/aac/AssistantTests.svelte';
    import { createSession } from '$lib/services/aacService';
    import { openTab, closeTab, setActiveTab, getOpenTabs, getActiveTabId, openTabs as openTabsStore } from '$lib/stores/aacStore.svelte';

    // --- State Management ---
    /** @type {'list' | 'create' | 'detail' | 'shared' | 'templates'} */
    let currentView = $state('list'); // Revert back to 'list'
    /** @type {string | null | undefined} */
    let currentLocale = $state(null);
    let lastAacRequest = '';
    /** @type {any | null} */
    let selectedAssistantData = $state(null);
    /** @type {number | null} */
    let lastAttemptedId = $state(null); // Correct Svelte 5 rune syntax
    let loadingDetail = $state(false); 
    let detailError = $state('');
    /** @type {boolean} */
    let startEditMode = $state(false); // New state for initial edit mode

    // --- Detail View Sub-Tab State ---
    /** @type {'properties' | 'chat' | 'edit' | 'share' | 'analytics' | 'analysis' | 'tests' | 'aac'} */
    let detailSubView = $state(!workspace?.support && $page.url.searchParams.get('startInEdit') === 'true' ? 'edit' : 'properties');

    // --- AAC Agent State ---
    /** @type {string|null} */
    let activeAacSessionId = $state(null);
    /** @type {string} */
    let aacFirstMessage = $state('');
    /** @type {boolean} Whether the terminal should auto-trigger skill startup */
    let aacSkillStartup = $state(false);
    /** @type {boolean} */
    let aacLaunching = $state(false);
    // Subscribe to the openTabs writable store so this list updates when tabs
    // are opened/closed anywhere in the app (#352, H6).
    let aacTabs = $derived($openTabsStore);

    /**
     * Launch an AAC skill session for the current assistant.
     * @param {string} skill
     */
    async function launchAacSkill(skill) {
        if (!selectedAssistantData?.id || aacLaunching || $sidebarBusy) return;
        aacLaunching = true;
        try {
            const lang = currentLocale === 'ca' ? 'Catalan' : currentLocale === 'es' ? 'Spanish' : currentLocale === 'eu' ? 'Basque' : 'English';
            const session = await createSession({
                assistantId: selectedAssistantData.id,
                skill,
                context: { language: lang },
            });
            const title = session.title || skill;
            openTab(session.id, title, selectedAssistantData.id, skill);
            activeAacSessionId = session.id;
            aacFirstMessage = '';
            aacSkillStartup = true;
            showSession(session.id, title, selectedAssistantData.id, skill, true);
        } catch (e) {
            console.error('AAC launch error:', e);
            detailError = `Agent error: ${e.message}`;
        }
        aacLaunching = false;
    }

    /**
     * Switch to an existing AAC session tab.
     * @param {string} sessionId
     */
    function switchToAacTab(sessionId) {
        setActiveTab(sessionId);
        activeAacSessionId = sessionId;
        aacFirstMessage = '';
        aacSkillStartup = false; // Existing session, don't re-trigger startup
        detailSubView = 'aac';
    }

    // --- API Configuration State ---
    let lambServerUrl = $state('');
    // Note: lambApiKey removed for security - now using user authentication tokens
    let userToken = $state('');
    let configError = $state('');

    // --- URL Handling --- 
    /** @type {Function|null} */
    let unsubscribePage = null;


    // --- Delete State ---
    let isDeleteModalOpen = $state(false);
    /** @type {number | null} */
    let assistantToDeleteId = $state(null);
    /** @type {string | null} */
    let assistantToDeleteName = $state(null);
    let isDeletingAssistant = $state(false);
    let deleteError = $state(''); // For errors displayed in the delete modal

    // --- Export State ---
    let isExporting = $state(false);
    /** @type {number | null} */
    let exportingId = $state(null);

    // --- Publish State ---
    let isPublishing = $state(false);
    let publishError = $state('');
    /** @type {import('$lib/services/publicationQuotas').Usage | null} */
    let quota = $state(null);
    let usageRequest = 0;
    const unavailable = $derived(selectedAssistantData?.enabled === false);
    const publicationBlocked = $derived.by(() => (unavailable || quota?.can_publish === false) && !selectedAssistantData?.published);

    async function refreshPublicationUsage() {
        const id = ++usageRequest;
        try {
            const latest = await publicationUsage();
            if (id === usageRequest) quota = typeof latest?.can_publish === 'boolean' ? latest : null;
        } catch {
            // The server always enforces the limit. A failed refresh must not strand the owner.
            if (id === usageRequest) quota = null;
        }
    }

    // --- Notification Modal State ---
    /** @type {{ isOpen: boolean, title: string, message: string, variant: 'success' | 'error' | 'info' }} */
    let notification = $state({ isOpen: false, title: '', message: '', variant: 'success' });

    /**
     * Show a notification modal (replaces alert() calls)
     * @param {'success' | 'error' | 'info'} variant
     * @param {string} title
     * @param {string} message
     */
    function showNotification(variant, title, message) {
        notification = { isOpen: true, title, message, variant };
    }

    // --- Knowledge Base State (for detail view) ---
    /** @type {import('$lib/services/knowledgeBaseService').KnowledgeBase[]} */
	let accessibleKnowledgeBases = $state([]);
	let loadingKnowledgeBases = $state(false);
	let knowledgeBaseError = $state('');
	let kbFetchTriggered = $state(false); // Flag to ensure fetch runs only once per applicable assistant load

    // --- Rubric State (for detail view) ---
    let rubricMarkdown = $state('');
    let loadingRubric = $state(false);
    let rubricError = $state('');
    let rubricFetchTriggered = $state(false);

    // --- Sharing State (for share tab) ---
    let showSharingModal = $state(false);
    /** @type {import('$lib/services/assistantSharing.js').Grant[]} */
    let sharedUsers = $state([]);
    let shareLoadFailed = $state(false);
    let shareRetry = $state(0);
    let permissionFailed = $state(false);
    let permissionRetry = $state(0);
    let loadingShares = $state(false);
    let canShare = $state(false);
    
    // --- Ownership & Access Level Check ---
    let isOwner = $derived.by(() => {
        if (!selectedAssistantData) return false;
        // Use backend-provided is_owner if available (check for both null and undefined)
        // This must be checked first — LTI creator users may not have $user.email populated
        if (selectedAssistantData.is_owner != null) return selectedAssistantData.is_owner;
        // Fallback to email comparison (only if email is available)
        if (!$user.email) return false;
        return selectedAssistantData.owner === $user.email;
    });
    
    /** @type {'full' | 'read_only' | 'shared' | null} */
    let accessLevel = $derived.by(() => {
        if (!selectedAssistantData) return null;
        return selectedAssistantData.access_level || (isOwner ? 'full' : 'shared');
    });
    
    // Can manage sharing: owner, system admin (read_only on any), or org admin (read_only in org)
    let canManageSharing = $derived.by(() => {
        return !workspace?.support && (isOwner || accessLevel === 'read_only');
    });
    
    // A same-organization chat link can also have access_level "shared".
    // Only an explicit grant carries the assistant's history and saved tests.
    let explicitlyShared = $derived(!workspace && selectedAssistantData?.explicitly_shared === true);
    let canInspect = $derived(isOwner || explicitlyShared || (!workspace && $user.data?.role === 'admin'));
    let canViewAnalytics = $derived(canInspect || accessLevel === 'read_only' || selectedAssistantData?.teaches_activity === true);

    // A Team owns its assistants collectively. Check the acting member's permission.
    let canDelete = $derived.by(() => {
        if (workspace?.support) return false;
        if (workspace) return isOwner && !selectedAssistantData?.published && selectedAssistantData?.can_delete_team_draft === true;
        if (isOwner) return true;
        // System admins have read_only access_level but can delete
        // Check administrator role from login data
        return $user.data?.role === 'admin';
    });

    // --- Templates View State ---
    let templatesView = $state('list'); // 'list' | 'create' | 'edit' | 'view'
    let editingTemplate = $state(null);
    let showDeleteTemplateModal = $state(false);
    let templateToDelete = $state(null);
    let templateFormData = $state({
        name: '',
        description: '',
        system_prompt: '',
        prompt_template: '',
        is_shared: false
    });
    // Client-side filtering/sorting/pagination state for templates
    let displayTemplates = $state([]);
    let templatesSearchTerm = $state('');
    let templatesSortBy = $state('updated_at');
    let templatesSortOrder = $state('desc');
    let templatesCurrentPage = $state(1);
    let templatesItemsPerPage = $state(10);
    let templatesTotalPages = $state(1);
    let templatesTotalItems = $state(0);

    // --- Functions --- 
    // A detail read can still finish after a teacher has started a new draft.
    // Leaving the detail view supersedes the request just like selecting another ID.
    let detailFetchSeq = 0;
    function leaveDetail() {
        detailFetchSeq++;
        lastAttemptedId = null;
        selectedAssistantData = null;
        loadingDetail = false;
    }

    /** Sets the view to the assistant creation form */
    function showCreateForm() {
        console.log("Navigating to create form");
        leaveDetail();
        currentView = 'create';
        startEditMode = false; // Ensure not starting in edit for create
        // Navigate to assistants path with query param
        goto(`${base}/assistants?view=create`, { replaceState: true });
    }

    /** Sets the view back to the list */
    function showList() {
        console.log("Navigating back to list view (assistants base path)");
        leaveDetail();
        currentView = 'list';
        startEditMode = false; // Ensure not starting in edit for list
        // Navigate to assistants base path without query params
        goto(`${base}/assistants`, { replaceState: true });
    }

    /** Sets the view to shared assistants */
    function showSharedAssistants() {
        console.log("Navigating to shared assistants view");
        leaveDetail();
        currentView = 'shared';
        startEditMode = false;
        // Navigate to assistants path with shared view query param
        goto(`${base}/assistants?view=shared`, { replaceState: true });
    }

    /** Sets the view to templates */
    function showTemplates() {
        console.log("Navigating to templates view");
        leaveDetail();
        currentView = 'templates';
        startEditMode = false;
        // Navigate to assistants path with templates view query param
        goto(`${base}/assistants?view=templates`, { replaceState: true });
    }

    /**
     * Only the latest request for the active view may navigate (#352, M12).
     * @param {number} id
     * @param {boolean} forceRefresh - Force refresh even if ID is the same (used after updates)
     */
    async function fetchAssistantDetail(id, forceRefresh = false) {
        if (lastAttemptedId === id && !forceRefresh) return; // Skip if same ID unless forcing refresh
        lastAttemptedId = id;
        const mySeq = ++detailFetchSeq;
        // startEditMode is already set by the subscription callback
        loadingDetail = true;
        detailError = '';
        selectedAssistantData = null;
        currentView = 'detail';

        try {
            console.log(`Fetching assistant ID: ${id}.`); // Removed edit log here
            const assistantData = await getAssistantById(id);
            if (mySeq !== detailFetchSeq) return; // a newer fetch has started — drop ours
            if (assistantData) {
                const fullAssistantData = {
                    ...normalizeAssistantData(assistantData),
                    id: assistantData.id.toString() // Ensure ID is string and overwrites any potential callback ID
                };
                selectedAssistantData = fullAssistantData;
                console.log("Assigned selectedAssistantData:", selectedAssistantData);
                // Update URL (remove startInEdit param if it was there) - this is fine now
                goto(`${base}/assistants?view=detail&id=${id}&aacTab=${$page.url.searchParams.get("aacTab") || "properties"}&aacRequest=${$page.url.searchParams.get("aacRequest") || ""}&analysisReport=${encodeURIComponent($page.url.searchParams.get("analysisReport") || "")}`, { replaceState: true, noScroll: true });
            } else {
                detailError = $_('assistant_not_found', { values: { id } });
                console.error(detailError);
                showList();
            }
        } catch (error) {
            if (mySeq !== detailFetchSeq) return;
            if (error instanceof Error && error.message.startsWith('Session expired')) return;
            console.error('Error fetching assistant details:', error);
            detailError = error instanceof Error ? error.message : $_('error_fetching_assistant');
            showList();
        } finally {
            if (mySeq === detailFetchSeq) loadingDetail = false;
        }
    }

    // --- Lifecycle --- 
    onMount(() => {
        console.log("Assistants page mounted");
        // Load config
        try {
            const config = getConfig();
            console.log('[DEBUG] Assistants page onMount: Config object received:', JSON.stringify(config, null, 2));
            if (config && config.api && config.api.baseUrl) {
                lambServerUrl = config.api.lambServer.replace(/\/$/, ''); // Remove trailing slash  
                console.log("LAMB config loaded for chat - API URL:", lambServerUrl);
                console.log("LAMB config loaded for chat - Using user authentication");
            } else {
                throw new Error('Missing required LAMB configuration (baseUrl).');
            }
        } catch (error) {
            configError = error instanceof Error ? error.message : 'Failed to load LAMB configuration.';
            console.error(configError);
            // Optionally disable chat tab if config fails
        }

        // Initialize user token from localStorage
        if (browser) {
            userToken = activeToken() || '';
            if (userToken) {
                console.log("User token loaded for chat authentication");
            } else {
                console.warn("No user token found - chat functionality may be limited");
            }
        }

        // Trigger KB fetch on mount to ensure auto-registration happens
        // This ensures existing KBs get registered in kb_registry table
        // Fire and forget - don't await to avoid blocking page initialization
        if (browser && userToken) {
            void refreshPublicationUsage();
            window.addEventListener('focus', refreshPublicationUsage);
            console.log("Triggering initial KB fetch for auto-registration");
            getKnowledgeBases()
                .then(() => console.log("Initial KB fetch completed successfully"))
                .catch(err => console.warn("Initial KB fetch failed (non-critical):", err));
        }

        currentLocale = $locale ?? null; // Handle potential undefined value from $locale

        unsubscribePage = page.subscribe(currentPage => {
            const viewParam = currentPage.url.searchParams.get('view');
            const idParam = currentPage.url.searchParams.get('id');
            const requested = currentPage.url.searchParams.get("aacTab");
            const requestedAacTab = workspace?.support ? null : assistantTab(requested, !!workspace);
            const aacRequest = currentPage.url.searchParams.get("aacRequest") || "";
            if (requestedAacTab) detailSubView = requestedAacTab;
            const startInEditParam = currentPage.url.searchParams.get('startInEdit');
            console.log(`[+page.svelte] URL Params: view=${viewParam}, id=${idParam}, startInEdit=${startInEditParam}`);
            
            const requestedStartEdit = !workspace?.support && startInEditParam === 'true';
            console.log(`[+page.svelte] requestedStartEdit evaluated to: ${requestedStartEdit}`);

            if (!workspace?.support && viewParam === 'create') {
                if (currentView !== 'create') {
                    console.log("URL indicates 'create' view.");
                    showCreateForm();
                }
            } else if (viewParam === 'shared') {
                if (currentView !== 'shared') {
                    console.log("URL indicates 'shared' view.");
                    showSharedAssistants();
                }
            } else if (viewParam === 'templates') {
                if (currentView !== 'templates') {
                    console.log("URL indicates 'templates' view.");
                    showTemplates();
                }
            } else if (viewParam === 'detail' && idParam) { 
                const assistantId = parseInt(idParam, 10);
                if (!isNaN(assistantId)) {
                    // Always update the desired edit mode state based on the URL
                    startEditMode = requestedStartEdit;
                    console.log(`[+page.svelte] Set startEditMode state to: ${startEditMode}`);

                    // Set the view to detail if not already there
                    if (currentView !== 'detail') {
                        currentView = 'detail';
                        detailSubView = requestedAacTab ?? 'properties';
                    }
                    
                    // Fetch only if the ID is different from the currently loaded one
                    if (selectedAssistantData?.id !== assistantId.toString() || aacRequest !== lastAacRequest) {
                        lastAacRequest = aacRequest;
                        console.log(`[+page.svelte] Fetching detail for new ID: ${assistantId}`); 
                        fetchAssistantDetail(assistantId); // Call without edit flag
                    } else {
                         console.log(`[+page.svelte] ID ${assistantId} already loaded. Skipping fetch.`);
                         // Ensure loading state is false if we skip fetch but are in detail view
                         loadingDetail = false;
                    }
                } else {
                    console.warn('Invalid assistant ID in URL parameter.');
                    showList();
                }
            } else if (currentView !== 'list') {
                console.log("URL indicates 'list' view.");
                showList();
            }
        });
    });

    onDestroy(() => {
        detailFetchSeq++;
        if (browser) window.removeEventListener('focus', refreshPublicationUsage);
        console.log("Assistants page unmounting");
        if (unsubscribePage) {
            unsubscribePage();
        }
    });

    // --- Reactive Effects --- 
    $effect(() => {
        // Update locale if it changes in the store
        if (($locale ?? null) !== currentLocale) { // Also handle potential undefined here
            console.log(`Locale changed from ${currentLocale} to ${$locale}`);
            currentLocale = $locale ?? null;
        }
    });

    // Effect to handle programmatic navigation to detail view (e.g., after creation)
    /**
     * Handles successful assistant creation.
     * Navigates to the list view.
     * @param {{ assistantId: number }} detail
     */
    function handleAssistantCreated({ assistantId }) {
    if (typeof assistantId === 'number') {
      const newAssistantId = assistantId;
      console.log(`Assistant created with ID: ${newAssistantId}, navigating to list view.`);
      goto(`${base}/assistants`, { replaceState: true });
    } else {
      console.error('handleAssistantCreated received invalid details');
      detailError = 'Failed to navigate to new assistant. Event detail missing.'; 
      showList();
    }
  }

    /**
     * Handles successful assistant update.
     * Navigates back to the list view.
     * @param {{ assistantId: number }} detail
     */
    function handleAssistantUpdated({ assistantId }) {
    const updatedAssistantId = assistantId;
    console.log(`Assistant updated with ID: ${updatedAssistantId}, navigating back to list view.`);
    showList(); 
  }



    /**
     * Handles the delete request from list or detail view.
     * Checks if the assistant is published and opens the confirmation modal.
     * @param {object} detail - Details of the assistant to delete.
     * @param {number} detail.id
     * @param {string} detail.name
     * @param {boolean | null | undefined} detail.published
     */
    function handleDeleteRequest({ detail }) { 
        const { id, name, published } = detail;
        console.log(`Delete request received for ID: ${id}, Name: ${name}, Published: ${published}`);

        if (published) {
            showNotification('info', 'Cannot Delete Published Assistant', currentLocale ? $_('assistants.deleteErrorPublished') : 'Cannot delete a published assistant. Please unpublish it first.');
            return;
        }

        // Set state for the modal
        assistantToDeleteId = id;
        assistantToDeleteName = name;
        deleteError = ''; // Clear previous errors
        isDeleteModalOpen = true;
    }

    /**
     * Handles the confirmation of the delete action.
     */
    async function handleDeleteConfirm() {
        console.log('[Delete Modal] handleDeleteConfirm called');
        if (!assistantToDeleteId) {
            console.log('[Delete Modal] No assistantToDeleteId, aborting delete');
            return;
        }

        isDeletingAssistant = true;
        deleteError = '';

        try {
            console.log(`[Delete Modal] Attempting to delete assistant ID: ${assistantToDeleteId}`);
            await deleteAssistant(assistantToDeleteId);
            console.log(`[Delete Modal] Assistant ${assistantToDeleteId} deleted successfully.`);

            // Close modal and reset state
            isDeleteModalOpen = false;
            const deletedId = assistantToDeleteId;
            assistantToDeleteId = null;
            assistantToDeleteName = null;

            // Check if we were deleting the currently viewed assistant
            if (currentView === 'detail' && selectedAssistantData?.id === deletedId.toString()) {
                // If deleting from detail view, navigate back to list
                console.log('[Delete Modal] Deleted from detail view, navigating to list');
                showList(); 
            } else {
                // If deleting from list view, reload the current page of the list
                console.log('[Delete Modal] Deleted from list view, navigating to list');
                showList(); 
                // Alternatively: await loadPaginatedAssistants(currentPage, ITEMS_PER_PAGE); // requires currentPage and ITEMS_PER_PAGE from AssistantsList
            }

            // Optional: Show success message (e.g., toast notification)

        } catch (error) {
            console.error(`[Delete Modal] Error deleting assistant ${assistantToDeleteId}:`, error);
            deleteError = error instanceof Error ? error.message : $_('assistants.deleteModal.deleteError', { default: 'Failed to delete assistant.' });
            // Keep modal open to show error
        } finally {
            isDeletingAssistant = false;
            console.log('[Delete Modal] handleDeleteConfirm finished');
        }
    }

    /**
     * Extracts filename from Content-Disposition header.
     * @param {string | null} dispositionHeader
     * @returns {string} The filename or a default value.
     */
    function getFilenameFromDisposition(dispositionHeader) {
        if (!dispositionHeader) return 'assistant_export.json';
        const filenameMatch = dispositionHeader.match(/filename=["']?([^"';]+)["']?/);
        return filenameMatch?.[1] || 'assistant_export.json';
    }

    /**
     * Handles the export request from list or detail view.
     * Calls the backend export endpoint and triggers download.
     * @param {object} detail - Details of the assistant to export.
     * @param {number} detail.id
     */
    async function handleExportRequest({ detail }) {
        const { id } = detail;
        console.log(`Export request received for ID: ${id}`);

        if (isExporting) return; // Prevent concurrent exports

        exportingId = id;
        isExporting = true;
        let userToken = null;

        try {
            // Get token
            if (browser) {
                userToken = activeToken();
            }
            if (!userToken) {
                throw new Error('Authentication token not found.');
            }

            // Get base URL (handle potential issues getting config)
            let serverUrl = '';
            try {
                const config = getConfig();
                serverUrl = config?.api?.lambServer;
                if (!serverUrl) throw new Error(); // Trigger catch block
            } catch (configErr) {
                 console.error('Failed to get server URL from config for export');
                 throw new Error('Configuration error, cannot determine export URL.');
            }

            const exportUrl = `${serverUrl.replace(/\/$/, '')}/creator/assistant/export/${id}`;
            console.log(`Fetching export from: ${exportUrl}`);

            // Make authenticated request
            const response = await fetch(exportUrl, {
                headers: {
                    'Authorization': `Bearer ${userToken}`
                }
            });

            if (!response.ok) {
                let errorDetail = `Failed to export assistant ${id}`;
                try {
                  const errorData = await response.json();
                  errorDetail = errorData?.detail || `${errorDetail} (Status: ${response.status})`;
                } catch (e) {
                    errorDetail = `${errorDetail} (Status: ${response.status})`;
                }
                throw new Error(errorDetail);
            }

            // Get filename from header
            const disposition = response.headers.get('Content-Disposition');
            const filename = getFilenameFromDisposition(disposition);

            // Get data as blob
            const blob = await response.blob();

            // Create download link and trigger click
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
            URL.revokeObjectURL(url);

            console.log(`Successfully triggered download for ${filename}`);

        } catch (error) {
            console.error('Error during assistant export:', error);
            showNotification('error', 'Export Failed', error instanceof Error ? error.message : 'Unknown error');
        } finally {
            isExporting = false;
            exportingId = null;
        }
    }

    /**
     * Handles toggling the publish status of the currently viewed assistant.
     */
    async function handlePublishToggle() {
        if (isPublishing || publicationBlocked) return;
        if (!selectedAssistantData || !selectedAssistantData.id) return;
        
        const assistantId = parseInt(selectedAssistantData.id, 10);
        const currentStatus = selectedAssistantData.published;
        const desiredStatus = !currentStatus;
        
        isPublishing = true;
        publishError = '';
        let userToken = null;

        try {
            if (browser) {
                userToken = activeToken();
            }
            if (!userToken) {
                throw new Error('Authentication token not found.');
            }
            
            console.log(`Attempting to set publish status for ${assistantId} to ${desiredStatus}`);
            const updatedAssistant = await setAssistantPublishStatus(assistantId, desiredStatus);

            // Update the local state with the full response from the API
            selectedAssistantData = {
                ...normalizeAssistantData(updatedAssistant),
                id: updatedAssistant.id?.toString?.() || updatedAssistant.id
            };
            console.log('Publish status updated successfully.');

            // Optional: Show success message (e.g., toast)

        } catch (error) {
            console.error('Error toggling publish status:', error);
            publishError = error instanceof Error ? error.message : 'Failed to update publish status.';
            showNotification('error', 'Error', publishError);
        } finally {
            isPublishing = false;
            void refreshPublicationUsage();
        }
    }

    /** Fetches accessible knowledge bases if needed for the detail view */
	async function fetchKnowledgeBasesForDetail() {
		if (loadingKnowledgeBases || kbFetchTriggered) return; // Don't refetch if loading or already triggered for this assistant

        // Fetch collection labels for every KB-based RAG processor.
        let ragProcessor = '';
        const callbackData = getAssistantMetadataObject(selectedAssistantData);
        ragProcessor = callbackData.rag_processor || '';

		if (!isKbBasedRag(ragProcessor)) {
			console.log('Skipping KB fetch for detail view (not KB-based RAG)');
            accessibleKnowledgeBases = []; // Clear if not needed
            knowledgeBaseError = '';
            kbFetchTriggered = true; // Mark as checked for this load
			return;
		}

		console.log('Fetching knowledge bases for detail view...');
		loadingKnowledgeBases = true;
		knowledgeBaseError = '';
		accessibleKnowledgeBases = []; // Clear previous list

		try {
			const kbs = await getKnowledgeBases();
			kbs.sort((a, b) => a.name.localeCompare(b.name)); 
			accessibleKnowledgeBases = kbs;
			console.log('Fetched KBs for detail view:', accessibleKnowledgeBases);
		} catch (err) {
			console.error('Error fetching knowledge bases for detail view:', err);
			knowledgeBaseError = err instanceof Error ? err.message : 'Failed to load knowledge bases';
		} finally {
			loadingKnowledgeBases = false;
            kbFetchTriggered = true; // Mark fetch as completed/attempted for this assistant load
		}
	}

    /** Fetches rubric markdown if needed for the detail view */
    async function fetchRubricForDetail() {
        if (loadingRubric || rubricFetchTriggered) return; // Don't refetch if loading or already triggered

        // Check if the currently displayed assistant uses rubric_rag
        let ragProcessor = '';
        let rubricId = '';
        const callbackData = getAssistantMetadataObject(selectedAssistantData);
        ragProcessor = callbackData.rag_processor || '';
        rubricId = callbackData.rubric_id || '';

        if (ragProcessor !== 'rubric_rag' || !rubricId) {
            console.log('Skipping rubric fetch for detail view (not rubric_rag or no rubric_id)');
            rubricMarkdown = ''; // Clear if not needed
            rubricError = '';
            rubricFetchTriggered = true; // Mark as checked for this load
            return;
        }

        console.log('Fetching rubric markdown for detail view...');
        loadingRubric = true;
        rubricError = '';
        rubricMarkdown = ''; // Clear previous content

        try {
            const markdown = await fetchRubricMarkdown(rubricId);
            rubricMarkdown = markdown;
            console.log('Fetched rubric markdown for detail view');
        } catch (err) {
            console.error('Error fetching rubric markdown for detail view:', err);
            rubricError = err instanceof Error ? err.message : 'Failed to load rubric';
        } finally {
            loadingRubric = false;
            rubricFetchTriggered = true; // Mark fetch as completed/attempted for this assistant load
        }
    }

    function handleSharingModalClose() {
        showSharingModal = false;
    }

    /** @param {import('$lib/services/assistantSharing.js').Grant[]} saved */
    function updateSharedUsers(saved) {
        sharedUsers = saved;
        shareLoadFailed = false;
    }

    // Effect to trigger KB and Rubric fetch when detail view is shown and assistant data is available
    $effect(() => {
        // Only run in browser
        if (!browser) return; 

        const assistantIdStr = selectedAssistantData?.id?.toString(); // Current assistant ID as string
        const lastAttemptedIdStr = lastAttemptedId?.toString(); // Last attempted ID as string

        if (currentView === 'detail' && assistantIdStr) {
            // Fetch only if the ID matches the last attempted one AND fetch hasn't been triggered for this ID
            // This prevents fetching if selectedAssistantData updates but the ID is still the one we are working on.
            if (assistantIdStr === lastAttemptedIdStr && !kbFetchTriggered) {
                 console.log(`$effect triggering KB fetch for detail view (ID: ${assistantIdStr})`);
                 fetchKnowledgeBasesForDetail(); // This sets kbFetchTriggered = true
            }
            if (assistantIdStr === lastAttemptedIdStr && !rubricFetchTriggered) {
                 console.log(`$effect triggering Rubric fetch for detail view (ID: ${assistantIdStr})`);
                 fetchRubricForDetail(); // This sets rubricFetchTriggered = true
            }
        } 
        
        // Reset trigger ONLY if the relevant ID changes OR we navigate away from detail
        // Check if the view is no longer detail OR if the loaded assistant ID is different from the one we last tried to load details for.
        if (currentView !== 'detail' || (assistantIdStr && lastAttemptedIdStr && assistantIdStr !== lastAttemptedIdStr)) { 
             if (kbFetchTriggered) { // Only reset if it was previously triggered
                 console.log(`$effect resetting KB fetch trigger. CurrentView: ${currentView}, assistantIdStr: ${assistantIdStr}, lastAttemptedIdStr: ${lastAttemptedIdStr}`);
                 kbFetchTriggered = false;
                 accessibleKnowledgeBases = []; // Clear KBs
                 knowledgeBaseError = ''; // Clear any previous errors
             }
             if (rubricFetchTriggered) { // Reset rubric fetch trigger as well
                 console.log(`$effect resetting Rubric fetch trigger`);
                 rubricFetchTriggered = false;
                 rubricMarkdown = ''; // Clear rubric markdown
                 rubricError = ''; // Clear any previous errors
             }
        }
    });

    // Cancel late results when the active assistant or tab changes. A failed
    // request never means the assistant has no recipients.
    $effect(() => {
        if (!browser || currentView !== 'detail' || !selectedAssistantData?.id || !userToken) return;
        void permissionRetry;
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 20000);
        let active = true;
        canShare = false;
        permissionFailed = false;
        permission(userToken, controller.signal).then(result => {
            if (active) canShare = result;
        }).catch(() => {
            if (active) permissionFailed = true;
        }).finally(() => clearTimeout(timer));
        return () => {
            active = false;
            clearTimeout(timer);
            controller.abort();
        };
    });

    $effect(() => {
        if (!browser || currentView !== 'detail' || detailSubView !== 'share' ||
            !selectedAssistantData?.id || !userToken) return;
        void shareRetry;
        let active = true;
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 20000);
        loadingShares = true;
        shareLoadFailed = false;
        sharedUsers = [];
        readShares(selectedAssistantData.id, userToken, controller.signal).then(rows => {
            if (active) sharedUsers = rows;
        }).catch(() => {
            if (active) shareLoadFailed = true;
        }).finally(() => {
            clearTimeout(timer);
            if (active) loadingShares = false;
        });
        return () => {
            active = false;
            clearTimeout(timer);
            controller.abort();
            showSharingModal = false;
        };
    });

</script>
{#if selectedAssistantData && !loadingDetail && !detailError && currentView === 'detail' && !['tests', 'analytics', 'analysis', 'edit', 'chat'].includes(detailSubView)}
<span hidden data-aac-resource="assistant" data-aac-id={selectedAssistantData.id} data-aac-tab={detailSubView}></span>
{/if}


<div class="flex flex-wrap gap-3 items-center justify-between mb-4">
    <h1 class="text-3xl font-bold text-brand">{currentLocale ? $_('assistants.title') : 'Learning Assistants'}</h1>
    {#if quota && (currentView === 'list' || (currentView === 'detail' && isOwner))}
        <PublicationMeter usage={quota} />
    {/if}
</div>

<!-- Tabs/View Navigation -->
<div class="mb-6 border-b border-gray-200">
    <nav class="-mb-px flex space-x-4" aria-label="Tabs">
        {#if !workspace?.support}
        <!-- Create View Button - Primary CTA, placed first -->
        <button
            class="whitespace-nowrap py-2.5 px-4 font-medium text-sm rounded-lg transition-all duration-150 inline-flex items-center gap-1.5 {currentView === 'create' ? 'bg-brand text-white shadow-md' : 'bg-emerald-600 text-white hover:bg-emerald-700 shadow-sm hover:shadow-md'}"
            style={currentView === 'create' ? 'background-color: #2271b3;' : ''}
            onclick={showCreateForm}
        >
            <!-- Plus icon -->
            <svg class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="2.5" viewBox="0 0 24 24">
                <path stroke-linecap="round" stroke-linejoin="round" d="M12 4.5v15m7.5-7.5h-15"/>
            </svg>
            {currentLocale ? $_('assistants.createAssistantTab') : 'Create Assistant'}
        </button>
        <!-- Separator -->
        <div class="h-6 w-px bg-gray-300 mx-1"></div>
        {/if}
        <!-- List View Button (Acts like a tab) -->
        <button
            class="whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm rounded-t-md transition-colors duration-150 {currentView === 'list' ? 'bg-brand text-white border-brand' : 'border-transparent text-gray-800 hover:text-gray-900 hover:border-gray-400'}"
            style={currentView === 'list' ? 'background-color: #2271b3; color: white; border-color: #2271b3;' : ''}
            onclick={showList} 
        >
            {currentLocale ? $_('assistants.myAssistantsTab') : 'My Assistants'}
        </button>
        <!-- Shared with Me View Button -->
        <button
            class="whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm rounded-t-md transition-colors duration-150 {currentView === 'shared' ? 'bg-brand text-white border-brand' : 'border-transparent text-gray-800 hover:text-gray-900 hover:border-gray-400'}"
            style={currentView === 'shared' ? 'background-color: #2271b3; color: white; border-color: #2271b3;' : ''}
            onclick={showSharedAssistants}
        >
            {currentLocale ? $_('assistants.sharedWithMeTab') : 'Shared with Me'}
        </button>
        <!-- Prompt Templates View Button -->
        <button
            class="whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm rounded-t-md transition-colors duration-150 {currentView === 'templates' ? 'bg-brand text-white border-brand' : 'border-transparent text-gray-800 hover:text-gray-900 hover:border-gray-400'}"
            style={currentView === 'templates' ? 'background-color: #2271b3; color: white; border-color: #2271b3;' : ''}
            onclick={showTemplates}
        >
            {currentLocale ? $_('promptTemplates.title', { default: 'Prompt Templates' }) : 'Prompt Templates'}
        </button>

        <!-- Detail View Tab (Only visible when active) -->
        {#if currentView === 'detail' && (selectedAssistantData || loadingDetail)}
             <div class="relative">
                <!-- Simplified Detail Tab Button (No Dropdown) -->
                <button
                    class="whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm rounded-t-md bg-brand text-white border-brand cursor-default" 
                    style='background-color: #2271b3; color: white; border-color: #2271b3;'
                    disabled
                >
                    {currentLocale ? $_('assistants.detailViewTab') : 'Assistant Detail'}
                    {#if selectedAssistantData} ({selectedAssistantData.name?.replace(/^\d+_/, '') || '...'}){/if}
                </button>
             </div>
        {/if}
    </nav>
</div>

<!-- Conditional Content Rendering -->
{#if currentView === 'list'}
    <div class="mt-6">
        <div class="bg-white shadow rounded-lg p-4 border border-gray-200">
            {#key $page.url.searchParams.get('aacRequest')}
            <AssistantsList
               on:delete={handleDeleteRequest}
               on:export={handleExportRequest}
            />
            {/key}
        </div>
    </div>
{:else if currentView === 'create'}
    <!-- Pass null to indicate creation mode -->
    <AssistantForm assistant={null} onFormSuccess={handleAssistantCreated} />
{:else if currentView === 'detail'}
    <!-- Detail View Sub-Tabs -->
    <div class="mb-4 border-b border-gray-300 flex flex-wrap gap-1">
        <button
            class="py-2 px-4 text-sm font-medium rounded-t-md {detailSubView === 'properties' ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}"
            onclick={() => detailSubView = 'properties'}
        >
            {currentLocale ? $_('assistants.detail.propertiesTab', { default: 'Properties' }) : 'Properties'}
        </button>
        {#if isOwner && !workspace?.support}
            <button
                class="py-2 px-4 text-sm font-medium rounded-t-md {detailSubView === 'edit' ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}"
                onclick={() => detailSubView = 'edit'}
            >
                {currentLocale ? $_('assistants.detail.editTab', { default: 'Edit' }) : 'Edit'}
            </button>
        {/if}
        {#if !teamMember && canShare && (isOwner || canManageSharing)}
            <button
                class="py-2 px-4 text-sm font-medium rounded-t-md {detailSubView === 'share' ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}"
                onclick={() => detailSubView = 'share'}
            >
                {currentLocale ? $_('assistants.detail.shareTab', { default: 'Share' }) : 'Share'}
            </button>
        {:else if permissionFailed && canManageSharing}
            <button type="button" class="px-3 py-2 text-sm text-brand underline"
                onclick={() => permissionRetry += 1}>{$_('assistants.sharing.retryPermission')}</button>
        {/if}
        {#if !workspace?.support}
        <button
            class="py-2 px-4 text-sm font-medium rounded-t-md {detailSubView === 'chat' ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}"
            onclick={() => detailSubView = 'chat'}
        >
            {currentLocale ? $_('assistants.detail.chatTab', { default: 'Chat' }) : 'Chat'} 
            {#if selectedAssistantData && selectedAssistantData.name}
                {currentLocale ? $_('assistants.detail.chatWith', { default: 'with' }) : 'with'} {selectedAssistantData.name.replace(/^\d+_/, '')}
            {/if}
        </button>
        {/if}
        {#if !workspace && canViewAnalytics}
            <button
                class="py-2 px-4 text-sm font-medium rounded-t-md {detailSubView === 'analytics' ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}"
                onclick={() => detailSubView = 'analytics'}
            >
                {currentLocale ? $_('assistants.detail.activityTab', { default: 'Activity' }) : 'Activity'}
            </button>
        {/if}
        {#if !workspace && canInspect}
            <button class="py-2 px-4 text-sm font-medium rounded-t-md {detailSubView === 'analysis' ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}" onclick={() => detailSubView = 'analysis'}>
                {$_('assistants.detail.analysisTab', {default: 'Activity analysis'})}
            </button>
        {/if}
        {#if canInspect}
            <button
                class="py-2 px-4 text-sm font-medium rounded-t-md {detailSubView === 'tests' ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}"
                onclick={() => detailSubView = 'tests'}
            >
                {$_('assistants.detail.testsTab')}
            </button>
        {/if}

        <!-- AAC session tabs (if any are open for this assistant) -->
        {#each aacTabs.filter(t => t.assistantId === selectedAssistantData?.id) as tab}
            <button
                class="group py-2 px-4 text-sm font-medium rounded-t-md flex items-center gap-1 {detailSubView === 'aac' && activeAacSessionId === tab.id ? 'bg-gray-100 border border-b-0 border-gray-300 text-brand' : 'text-gray-600 hover:text-gray-800'}"
                onclick={() => switchToAacTab(tab.id)}
            >
                🤖 <span class="max-w-[120px] truncate">{tab.title}</span>
                <span
                    role="button"
                    tabindex="0"
                    onclick={(e) => { e.stopPropagation(); closeTab(tab.id); if (activeAacSessionId === tab.id) detailSubView = 'properties'; }}
                    onkeydown={(e) => { if (e.key === 'Enter') { e.stopPropagation(); closeTab(tab.id); if (activeAacSessionId === tab.id) detailSubView = 'properties'; }}}
                    class="ml-1 opacity-0 group-hover:opacity-60 hover:opacity-100 text-xs cursor-pointer"
                    title="Close session"
                >✕</span>
            </button>
        {/each}


    </div>

    <!-- Wrapper for Detail Content -->
    <div class="bg-white shadow rounded-lg border border-gray-200"> 
    {#if loadingDetail}
        <p>{currentLocale ? $_('assistants.loadingDetail') : 'Loading assistant details...'}</p>
    {:else if detailError}
        <div class="bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
            <strong class="font-bold">{currentLocale ? $_('assistants.errorTitle') : 'Error:'}</strong>
            <span class="block sm:inline">{detailError}</span>
            <button class="ml-4 underline" onclick={showList}>{currentLocale ? $_('common.backToList') : 'Back to list'}</button>
        </div>
    {:else if selectedAssistantData}
        {#if explicitlyShared}
            <aside class="border-b border-blue-200 bg-blue-50 px-6 py-3 text-sm text-blue-900" data-testid="shared-activity-notice">
                <strong>{$_('sharedActivity.shared')}</strong> {$_('sharedActivity.recipient')}
            </aside>
        {/if}

        {#if isOwner && teamMember && !workspace?.support && (detailSubView === 'properties' || detailSubView === 'edit')}
            <aside class="border-b border-blue-200 bg-blue-50 px-6 py-3 text-sm text-blue-900" data-testid="team-publication-guidance">
                {selectedAssistantData.published ? teamText($locale).liveHelp : teamText($locale).draftHelp}
            </aside>
        {/if}

        <!-- Render content based on the active sub-tab -->
        {#if detailSubView === 'properties'}
            <!-- Header for Properties View -->
            <!-- Add key based on assistant ID to force re-render when data changes -->
            {#key selectedAssistantData?.id}
            
            <!-- Read-only banner for admin/org-admin viewing other user's assistant -->
            {#if !workspace?.support && !isOwner && accessLevel === 'read_only'}
                <div class="bg-amber-50 border-b border-amber-200 px-6 py-2 flex items-center gap-2">
                    <svg class="w-4 h-4 text-amber-600 flex-shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13 16h-1v-4h-1m1-4h.01M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                    <span class="text-sm text-amber-700">
                        {currentLocale ? $_('assistants.detail.readOnlyBanner', { default: 'Read-only view — This assistant belongs to {owner}', values: { owner: selectedAssistantData?.owner || '' } }) : `Read-only view — This assistant belongs to ${selectedAssistantData?.owner || ''}`}
                    </span>
                </div>
            {/if}
            
            <div class="flex justify-between items-center px-6 py-4 border-b border-gray-200">
                <h2 class="text-xl font-semibold text-gray-800">
                    {currentLocale ? $_('assistants.detail.propertiesTitle', { default: 'Assistant Properties' }) : 'Assistant Properties'}
                </h2>
                <div class="flex space-x-2">
                    {#key selectedAssistantData.id}
                        <AssistantAvailability assistant={selectedAssistantData}
                            editable={!workspace?.support && (isOwner || accessLevel === 'read_only')}
                            onsaved={(enabled) => selectedAssistantData = { ...selectedAssistantData, enabled }} />
                    {/key}
                    {#if isOwner && !workspace?.support}
                        <!-- Edit Button (Owner Only) -->
                        <button 
                            type="button" 
                            class="px-3 py-1 text-sm font-medium rounded text-indigo-600 bg-white border border-indigo-600 hover:bg-indigo-100 transition-colors"
                            onclick={() => detailSubView = 'edit'}
                        >
                            {currentLocale ? $_('common.edit', { default: 'Edit' }) : 'Edit'}
                        </button>
                    {/if}
                    
                    
                    <!-- Export Button -->
                    <button 
                        type="button" 
                        class="px-3 py-1 text-sm font-medium rounded bg-green-600 text-white hover:bg-green-700 transition-colors"
                        onclick={() => handleExportRequest({ detail: { id: selectedAssistantData.id } })}
                        disabled={isExporting && exportingId === selectedAssistantData.id} 
                    >
                        {#if isExporting && exportingId === selectedAssistantData.id}
                             <svg class="animate-spin -ml-1 mr-2 h-4 w-4 text-white inline" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
                             {currentLocale ? $_('common.exporting', { default: 'Exporting...' }) : 'Exporting...'}
                        {:else}
                            {currentLocale ? $_('common.export', { default: 'Export' }) : 'Export'}
                        {/if}
                    </button>
                    
                    {#if isOwner && !teamMember && !workspace?.support}
                        <!-- Publish/Unpublish Button (Owner Only) -->
                        <button 
                            type="button" 
                            class={`px-3 py-1 text-sm font-medium rounded text-white transition-colors ${selectedAssistantData?.published 
                                ? 'bg-yellow-600 hover:bg-yellow-700 disabled:bg-gray-400 disabled:cursor-not-allowed' 
                                : 'bg-green-600 hover:bg-green-700 disabled:bg-gray-400 disabled:cursor-not-allowed'}`}
                            onclick={handlePublishToggle}
                            title={unavailable ? $_('assistantAvailability.beforePublish') : publicationBlocked ? $_('publicationQuota.blocked') : undefined}
                            disabled={isPublishing || publicationBlocked}
                        >
                            {#if isPublishing}
                               <svg class="animate-spin -ml-1 mr-2 h-4 w-4 text-white inline" xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24"><circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle><path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"></path></svg>
                               {currentLocale ? $_('common.updating', { default: 'Updating...' }) : 'Updating...'}
                            {:else if selectedAssistantData?.published}
                                {currentLocale ? $_('common.unpublish', { default: 'Unpublish' }) : 'Unpublish'}
                            {:else}
                                {currentLocale ? $_('common.publish', { default: 'Publish' }) : 'Publish'} 
                            {/if}
                        </button>
                    {/if}
                    
                    {#if canDelete}
                        <!-- Delete assistant -->
                        <button 
                            type="button" 
                            class="px-3 py-1 text-sm font-medium rounded bg-red-600 text-white hover:bg-red-700 transition-colors"
                            onclick={() => handleDeleteRequest({ detail: { id: selectedAssistantData.id, name: selectedAssistantData.name, published: selectedAssistantData.published }})}
                        >
                            {currentLocale ? $_('common.delete') : 'Delete'}
                        </button>
                    {/if}
                </div>
            </div>
            
            <!-- Flex container for Form and LTI/Config Box -->
            <div class="flex flex-col md:flex-row md:space-x-6 px-6 py-4">
                <!-- Main Details Display (Read-only) -->
                <div class="flex-grow md:w-2/3 space-y-4">
                    <!-- Name -->
                    <div>
                        <div class="block text-sm font-medium text-gray-700">{$_('assistants.form.name.label')} <span class="text-red-600">*</span></div>
                        <div class="mt-1 block w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm bg-gray-100 cursor-not-allowed sm:text-sm text-gray-900">
                            {selectedAssistantData.name?.replace(/^\d+_/, '') || (currentLocale ? $_('common.notAvailable', { default: 'N/A' }) : 'N/A')}
                        </div>
                    </div>
                    <!-- Description -->
                    <div>
                        <div class="block text-sm font-medium text-gray-700">{$_('assistants.form.description.label', { default: 'Description' })}</div>
                        <div class="mt-1 block w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm bg-gray-100 sm:text-sm min-h-[6em] whitespace-pre-wrap select-text cursor-text text-gray-900">
                            {selectedAssistantData.description || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                        </div>
                    </div>
                     <!-- System Prompt -->
                    <div>
                        <div class="block text-sm font-medium text-gray-700">{$_('assistants.form.systemPrompt.label', { default: 'System Prompt' })}</div>
                        <div class="mt-1 block w-full px-3 py-2 border border-gray-300 rounded-md shadow-sm bg-gray-100 sm:text-sm min-h-[8em] whitespace-pre-wrap select-text cursor-text text-gray-900">
                            {selectedAssistantData.system_prompt || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                        </div>
                    </div>
                    <!-- Prompt Template -->
                    <div>
                        <div class="block text-sm font-medium text-gray-700">{$_('assistants.form.promptTemplate.label', { default: 'Prompt Template' })}</div>
                        <div class="mt-1 block w-full px-4 py-3 border border-gray-300 rounded-md shadow-sm bg-gray-100 sm:text-sm max-h-96 overflow-y-auto whitespace-pre-wrap select-text cursor-text text-gray-900">
                            {selectedAssistantData.prompt_template || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                        </div>
                    </div>

                    <!-- Selected Rubric (if rubric_rag) - Moved here below prompt template -->
                    {#if selectedAssistantData}
                        {@const apiCallback = getAssistantMetadataObject(selectedAssistantData)}
                        {#if apiCallback.rag_processor === 'rubric_rag'}
                            <div class="mt-6 pt-6 border-t border-gray-200">
                                <div class="block text-sm font-medium text-gray-700 mb-2">{$_('assistants.form.rubric.selectedLabel', { default: 'Selected Rubric' })}</div>
                                {#if loadingRubric}
                                    <div class="bg-white border border-gray-200 p-3 rounded-md text-gray-500 italic text-sm">
                                        {$_('assistants.form.rubric.loading', { default: 'Loading rubric...' })}
                                    </div>
                                {:else if rubricError}
                                    <div class="bg-red-50 border border-red-200 p-3 rounded-md text-red-600 text-sm">
                                        <strong>{$_('assistants.form.rubric.error', { default: 'Error loading rubric:' })}</strong> {rubricError}
                                    </div>
                                {:else if rubricMarkdown}
                                    <div class="bg-white border border-gray-300 rounded-md p-4">
                                        <!-- Rubric metadata -->
                                        <div class="mb-3 pb-3 border-b border-gray-200">
                                            <div class="text-xs text-gray-600 space-y-1">
                                                <div>
                                                    <span class="font-medium">{$_('assistants.form.rubric.id', { default: 'Rubric ID:' })}</span> 
                                                    <code class="ml-1 text-xs bg-gray-100 px-1 py-0.5 rounded">{apiCallback.rubric_id || 'N/A'}</code>
                                                </div>
                                                <div>
                                                    <span class="font-medium">{$_('assistants.form.rubric.format.label', { default: 'Format:' })}</span> 
                                                    <span class="ml-1 inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-blue-100 text-blue-800">
                                                        {apiCallback.rubric_format || 'markdown'}
                                                    </span>
                                                </div>
                                            </div>
                                        </div>
                                        <!-- Rubric Markdown Content in collapsible -->
                                        <details open>
                                            <summary class="cursor-pointer text-sm font-medium text-blue-600 hover:text-blue-800 mb-2">
                                                {$_('assistants.form.rubric.viewRubric', { default: 'View Rubric Content' })}
                                            </summary>
                                            <div class="mt-3 p-4 bg-gray-50 border border-gray-200 rounded max-h-96 overflow-y-auto">
                                                <pre class="text-xs whitespace-pre-wrap font-mono text-gray-800">{rubricMarkdown}</pre>
                                            </div>
                                        </details>
                                    </div>
                                {:else}
                                    <div class="bg-white border border-gray-200 p-3 rounded-md text-gray-500 italic text-sm">
                                        {apiCallback.rubric_id || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                                    </div>
                                {/if}
                            </div>
                        {/if}
                    {/if}
                </div>

                <!-- Right Column: LTI and Configuration -->
                {#if selectedAssistantData}
                    <div class="md:w-1/3 mt-6 md:mt-0 space-y-4"> 
                        <!-- LTI Publish Details (Conditional) -->
                        {#if !workspace?.support && !teamMember && selectedAssistantData.published}
                            <div class="p-4 border border-blue-200 rounded bg-blue-50">
                                <h3 class="text-lg font-semibold text-blue-800 mb-2">
                                    {currentLocale ? $_('assistants.detail.ltiTitle', { default: 'LTI Publish Details' }) : 'LTI Publish Details'}
                                </h3>
                                {console.log('Checking selectedAssistantData for LTI box:', selectedAssistantData)}
                                <div class="space-y-1 text-sm text-blue-700 break-words">
                                    <div>
                                        <span class="font-medium">{currentLocale ? $_('assistants.detail.ltiAssistantName', { default: 'Assistant Name' }) : 'Assistant Name'}:</span> 
                                        <code class="ml-1 bg-blue-100 px-1 rounded">{selectedAssistantData.name}</code>
                                    </div>
                                    <div>
                                        <span class="font-medium">{currentLocale ? $_('assistants.detail.ltiModelId', { default: 'Model ID' }) : 'Model ID'}:</span> 
                                        <code class="ml-1 bg-blue-100 px-1 rounded">{selectedAssistantData.id}</code>
                                    </div>
                                    <div>
                                        <span class="font-medium">{currentLocale ? $_('assistants.detail.ltiToolUrl', { default: 'Tool URL' }) : 'Tool URL'}:</span> 
                                        <code class="ml-1 bg-blue-100 px-1 rounded">{lambServerUrl}/lamb/v1/lti_users/lti</code>
                                    </div>
                                    <div>
                                        <span class="font-medium">{currentLocale ? $_('assistants.detail.ltiConsumerKey', { default: 'Consumer Key' }) : 'Consumer Key'}:</span> 
                                        <code class="ml-1 bg-blue-100 px-1 rounded">{selectedAssistantData.oauth_consumer_name || (currentLocale ? $_('common.notAvailable', { default: 'N/A' }) : 'N/A')}</code>
                                    </div>
                                    <div>
                                        <span class="font-medium">{currentLocale ? $_('assistants.detail.ltiSecret', { default: 'Secret' }) : 'Secret'}:</span> 
                                        <code class="ml-1 bg-blue-100 px-1 rounded">ASK ADMIN FOR THE SECRET</code>
                                    </div>
                                </div>
                            </div>
                        {/if}
                        
                        <!-- Configuration Section -->
                        <div class="p-4 border border-gray-200 rounded bg-gray-50">
                            <h3 class="text-lg font-semibold text-gray-800 mb-2">
                                {currentLocale ? $_('assistants.detail.configuration', { default: 'Configuration' }) : 'Configuration'}
                            </h3>

                            <!-- Parse metadata -->
                            {#if selectedAssistantData}
                                {@const apiCallback = getAssistantMetadataObject(selectedAssistantData)}

                                <div class="space-y-3 text-sm">
                                    <!-- Prompt Processor -->
                                    <div>
                                        <div class="font-medium text-gray-700 mb-1">
                                            {currentLocale ? $_('assistants.form.promptProcessor.label', { default: 'Prompt Processor' }) : 'Prompt Processor'}
                                        </div>
                                        <div class="bg-white border border-gray-200 p-2 rounded">
                                            {apiCallback.prompt_processor || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                                        </div>
                                    </div>

                                    <!-- Connector -->
                                    <div>
                                        <div class="font-medium text-gray-700 mb-1">
                                            {currentLocale ? $_('assistants.form.connector.label', { default: 'Connector' }) : 'Connector'}
                                        </div>
                                        <div class="bg-white border border-gray-200 p-2 rounded">
                                            {apiCallback.connector || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                                        </div>
                                    </div>

                                    <!-- Language Model -->
                                    <div>
                                        <div class="font-medium text-gray-700 mb-1">
                                            {currentLocale ? $_('assistants.form.llm.label', { default: 'Language Model (LLM)' }) : 'Language Model (LLM)'}
                                        </div>
                                        <div class="bg-white border border-gray-200 p-2 rounded">
                                            {apiCallback.llm || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                                        </div>
                                    </div>

                                    {#if apiCallback.temperature === 'lowest' || apiCallback.temperature === 'high'}
                                        <div>
                                            <div class="font-medium text-gray-700 mb-1">{$_('assistants.form.temperature.label')}</div>
                                            <div class="bg-white border border-gray-200 p-2 rounded">
                                                {$_('assistants.form.temperature.' + apiCallback.temperature)}
                                            </div>
                                        </div>
                                    {/if}

                                    <!-- Vision Capability -->
                                    <div>
                                        <div class="font-medium text-gray-700 mb-1">
                                            {currentLocale ? $_('assistants.form.vision.label', { default: 'Vision Capability' }) : 'Vision Capability'}
                                        </div>
                                        <div class="bg-white border border-gray-200 p-2 rounded">
                                            {#if apiCallback.capabilities?.vision}
                                                <span class="inline-flex items-center text-green-800">
                                                    <svg class="w-4 h-4 mr-2" fill="currentColor" viewBox="0 0 20 20">
                                                        <path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clip-rule="evenodd"></path>
                                                    </svg>
                                                    {currentLocale ? $_('assistants.form.vision.enabled', { default: 'Enabled' }) : 'Enabled'}
                                                </span>
                                            {:else}
                                                <span class="text-gray-500">
                                                    {currentLocale ? $_('assistants.form.vision.disabled', { default: 'Disabled' }) : 'Disabled'}
                                                </span>
                                            {/if}
                                        </div>
                                    </div>

                                    <!-- Image Generation Capability -->
                                    <div>
                                        <div class="font-medium text-gray-700 mb-1">
                                            Image Generation
                                        </div>
                                        <div class="bg-white border border-gray-200 p-2 rounded">
                                            {#if apiCallback.capabilities?.image_generation}
                                                <span class="inline-flex items-center text-green-800">
                                                    <svg class="w-4 h-4 mr-2" fill="currentColor" viewBox="0 0 20 20">
                                                        <path fill-rule="evenodd" d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z" clip-rule="evenodd"></path>
                                                    </svg>
                                                    Enabled
                                                </span>
                                            {:else}
                                                <span class="text-gray-500">
                                                    Disabled
                                                </span>
                                            {/if}
                                        </div>
                                    </div>

                                    <!-- RAG Processor -->
                                    <div>
                                        <div class="font-medium text-gray-700 mb-1">
                                            {currentLocale ? $_('assistants.form.ragProcessor.label', { default: 'RAG Processor' }) : 'RAG Processor'}
                                        </div>
                                        <div class="bg-white border border-gray-200 p-2 rounded">
                                            {apiCallback.rag_processor?.replace(/_/g, ' ').replace(/\b\w/g, l => l.toUpperCase()) || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                                        </div>
                                    </div>
                                    
                                    <!-- Conditional RAG Options -->
                                    {#if apiCallback.rag_processor && apiCallback.rag_processor !== 'no_rag'}
                                        <div class="pt-3 mt-3 border-t border-gray-300 space-y-3">
                                            <h4 class="text-md font-medium text-gray-700">{$_('assistants.form.ragOptions.title', { default: 'RAG Options' })}</h4>
                                            
                                            <!-- RAG Top K (Hide if single_file_rag or rubric_rag) -->
                                            {#if apiCallback.rag_processor !== 'single_file_rag' && apiCallback.rag_processor !== 'rubric_rag'}
                                                <div>
                                                    <div class="font-medium text-gray-700 mb-1">{$_('assistants.form.ragTopK.label', { default: 'RAG Top K' })}</div>
                                                    <div class="bg-white border border-gray-200 p-2 rounded w-24 text-center">
                                                        {selectedAssistantData.RAG_Top_k ?? 3}
                                                    </div>
                                                </div>
                                            {/if}

                                            <!-- Knowledge bases for all collection-based RAG processors -->
                                            {#if isKbBasedRag(apiCallback.rag_processor)}
                                                <div>
                                                    <div class="font-medium text-gray-700 mb-1">{$_('assistants.form.knowledgeBases.label', { default: 'Knowledge Bases' })}</div>
                                                    {#if loadingKnowledgeBases}
                                                        <div class="bg-white border border-gray-200 p-2 rounded text-gray-500 italic">
                                                            {$_('assistants.form.knowledgeBases.loading', { default: 'Loading...' })}
                                                        </div>
                                                    {:else if knowledgeBaseError}
                                                         <div class="bg-red-50 border border-red-200 p-2 rounded text-red-600 italic">
                                                             {$_('assistants.form.knowledgeBases.error', { default: 'Error loading KBs' })}
                                                         </div>
                                                    {:else if selectedAssistantData.RAG_collections}
                                                        <div class="bg-white border border-gray-200 p-2 rounded space-y-1">
                                                            {#each selectedAssistantData.RAG_collections.split(',') as kbId}
                                                                {@const kb = accessibleKnowledgeBases.find(k => k.id === kbId)}
                                                                <span class="inline-block bg-gray-200 rounded px-2 py-0.5 text-xs font-medium text-gray-700">
                                                                    {kb ? kb.name : `${kbId} (Not Found)`}
                                                                </span>
                                                            {/each}
                                                        </div>
                                                    {:else}
                                                        <div class="bg-white border border-gray-200 p-2 rounded text-gray-500 italic">
                                                            {$_('common.none', { default: 'None' })}
                                                        </div>
                                                    {/if}
                                                </div>
                                            {/if}

                                            <!-- Selected File (if single_file_rag) -->
                                            {#if apiCallback.rag_processor === 'single_file_rag'}
                                                <div>
                                                    <div class="font-medium text-gray-700 mb-1">{$_('assistants.form.singleFile.selectedLabel', { default: 'Selected File' })}</div>
                                                    <div class="bg-white border border-gray-200 p-2 rounded break-all">
                                                        {apiCallback.file_path || (currentLocale ? $_('common.notSpecified', { default: 'Not specified' }) : 'Not specified')}
                                                    </div>
                                                </div>
                                            {/if}
                                        </div>
                                    {/if}
                                </div>
                            {/if}
                        </div>
                    </div>
                {/if}
            </div>
            
            <!-- Creation / Update Dates at Bottom -->
            {#if selectedAssistantData}
                <div class="px-6 py-4 border-t border-gray-200 mt-6">
                    <div class="flex flex-col sm:flex-row sm:space-x-8 text-sm text-gray-600">
                        <div>
                            <span class="font-medium text-gray-700">{currentLocale ? $_('assistants.detail.created', { default: 'Created:' }) : 'Created:'}</span>
                            <span class="ml-2">{formatDateForTable(selectedAssistantData.created_at)}</span>
                        </div>
                        <div>
                            <span class="font-medium text-gray-700">{currentLocale ? $_('assistants.detail.updated', { default: 'Updated:' }) : 'Updated:'}</span>
                            <span class="ml-2">{formatDateForTable(selectedAssistantData.updated_at)}</span>
                        </div>
                    </div>
                </div>
            {/if}
            {/key}

        {:else if detailSubView === 'edit'}
            <!-- Edit View -->
            <div class="px-6 py-4">
                <div class="mb-6 pb-4 border-b border-gray-200">
                    <h2 class="text-xl font-semibold text-gray-800">
                        {currentLocale ? $_('assistants.detail.editTitle', { default: 'Edit Assistant' }) : 'Edit Assistant'}
                    </h2>
                </div>
                
                <!-- Assistant Form -->
                <div class="w-full">
                    <AssistantForm 
                        assistant={selectedAssistantData}
                        onFormSuccess={() => {
                            // Refresh the assistant data after successful update with forceRefresh
                            fetchAssistantDetail(selectedAssistantData.id, true);
                            detailSubView = 'properties'; // Switch back to properties view
                        }}
                        onCancel={() => {
                            // Switch back to properties view when user cancels
                            detailSubView = 'properties';
                        }}
                    />
                </div>
            </div>
        {:else if detailSubView === 'share'}
            <!-- Share Tab Content - Clean List View -->
            <div class="px-6 py-6">
                <div class="mb-4">
                    <h2 class="text-xl font-semibold text-gray-800 mb-2">
                        {currentLocale ? $_('assistants.sharing.title', { default: 'Shared Users' }) : 'Shared Users'}
                    </h2>
                    <p class="text-sm text-gray-600 mb-4">
                        <strong>{$_('sharedActivity.scope')}</strong> {$_('sharedActivity.grant')} {$_('sharedActivity.privacy')}
                    </p>
                </div>

                {#if loadingShares}
                    <div class="flex items-center justify-center py-8">
                        <div class="text-gray-500">{$_('assistants.sharing.loading')}</div>
                    </div>
                {:else if shareLoadFailed}
                    <div class="p-3 text-red-700" role="alert">
                        {$_('assistants.sharing.loadFailed')}
                        <button type="button" class="ml-2 underline" onclick={() => shareRetry += 1}>{$_('assistants.sharing.retry')}</button>
                    </div>
                {:else if sharedUsers.length === 0}
                    <div class="bg-gray-50 border border-gray-200 rounded-lg p-6 text-center">
                        <p class="text-gray-600">
                            {currentLocale ? $_('assistants.sharing.noShares', { default: 'This assistant is not shared with anyone yet.' }) : 'This assistant is not shared with anyone yet.'}
                        </p>
                    </div>
                {:else}
                    <div class="bg-white border border-gray-200 rounded-lg overflow-hidden mb-4">
                        <div class="divide-y divide-gray-200">
                            {#each sharedUsers as share (share.user_id)}
                                <div class="px-4 py-3 flex items-center justify-between hover:bg-gray-50">
                                    <div class="flex-1">
                                        <div class="font-medium text-gray-900">{share.user_name}</div>
                                        <div class="text-sm text-gray-500">{share.user_email}</div>
                                    </div>
                                    <div class="text-xs text-gray-400">
                                        {$_('assistants.sharing.sharedBy', {values:{name: share.shared_by_name}})}
                                    </div>
                                </div>
                            {/each}
                        </div>
                    </div>
                {/if}

                <div class="mt-6">
                    <button
                        class="px-4 py-2 bg-blue-600 text-white rounded-md hover:bg-blue-700 transition-colors"
                        disabled={loadingShares || shareLoadFailed || !canShare}
                        onclick={() => showSharingModal = true}
                    >
                        {currentLocale ? $_('assistants.sharing.manageButton', { default: 'Manage Shared Users' }) : 'Manage Shared Users'}
                    </button>
                </div>
            </div>

            <!-- Sharing Modal -->
            {#if showSharingModal}
                <AssistantSharingModal 
                    assistant={selectedAssistantData}
                    token={userToken}
                    onClose={handleSharingModalClose}
                    onSaved={updateSharedUsers}
                    onRead={updateSharedUsers}
                />
            {/if}
        {:else if detailSubView === 'chat'}
            {#if configError}
                <div class="bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                    <strong class="font-bold">{currentLocale ? $_('assistants.detail.configErrorTitle', { default: 'Configuration Error:' }) : 'Configuration Error:'}</strong>
                    <span class="block sm:inline">{configError} - {currentLocale ? $_('assistants.chatDisabled') : 'Chat functionality is disabled.'}</span>
                </div>
            {:else if userToken}
                <!-- Header for Chat View (Optional: can add title or keep it clean) -->
                <div class="px-6 py-4 border-b border-gray-200">
                     <h2 class="text-xl font-semibold text-gray-800">
                        {currentLocale ? $_('assistants.detail.chatTitle', { default: 'Chat' }) : 'Chat'}
                     </h2>
                </div>
                <span hidden data-aac-resource="assistant" data-aac-id={selectedAssistantData.id} data-aac-tab="chat"></span>
                {#key lastAttemptedId}
                <ChatInterface
                    assistantId={selectedAssistantData.id}
                    initialModel={selectedAssistantData.llm}
                    unavailableMessage={unavailable ? $_('assistantAvailability.readOnly') : ''}
                />
                {/key}
            {:else}
                <!-- Should not happen if configError is handled, but as fallback -->
                <p>{currentLocale ? $_('assistants.chatLoadingConfig') : 'Loading chat configuration...'}</p>
            {/if}
        {:else if !workspace && detailSubView === 'analysis' && (canInspect || selectedAssistantData.teaches_activity)}
            <div data-aac-resource="assistant" data-aac-id={selectedAssistantData.id} data-aac-tab="analysis">
                {#key selectedAssistantData.id}<ActivityAnalysis assistantId={selectedAssistantData.id} reportId={$page.url.searchParams.get('analysisReport') || ''} />{/key}
            </div>
        {:else if !workspace && detailSubView === 'analytics' && canViewAnalytics}
            <!-- Analytics Tab Content -->
            <div class="px-6 py-4">
                {#key selectedAssistantData.id + ':' + $page.url.searchParams.get('aacRequest')}
                <ChatAnalytics assistant={selectedAssistantData} aggregateOnly={!canInspect && !selectedAssistantData.teaches_activity} />
                {/key}
            </div>
        {:else if detailSubView === 'tests' && canInspect}
            <!-- Tests Tab -->
            {#key selectedAssistantData.id + ':' + $page.url.searchParams.get('aacRequest')}
            <AssistantTests
                readOnly={!isOwner}
                assistantId={selectedAssistantData.id}
                onLaunchSkill={(skill) => launchAacSkill(skill)}
            />
            {/key}
        {:else if detailSubView === 'aac' && activeAacSessionId}
            <div class="p-6"><button onclick={() => showSession(activeAacSessionId)}>Open this conversation in AAC</button></div>
        {/if}
    {/if}
    </div> <!-- Closes Wrapper for Detail Content -->
<!-- End of detail view content -->
{:else if currentView === 'shared'}
    <!-- Shared with Me View -->
    <div class="mt-6">
        <div class="bg-white shadow rounded-lg p-4 border border-gray-200">
            <AssistantsList
               showShared={true}
               on:delete={handleDeleteRequest}
               on:export={handleExportRequest}
            />
        </div>
    </div>
{:else if currentView === 'templates'}
    <!-- Prompt Templates View - Embedded content only -->
    <div class="mt-6">
        <PromptTemplatesContent />
    </div>
{:else}
    <!-- Fallback for when currentView is not list, create, detail, or shared (should not happen) -->
    <p>{currentLocale ? $_('assistants.noAssistantData') : 'Assistant data not available.'}</p>
{/if} 


<!-- Delete Confirmation Modal -->
<ConfirmationModal
    bind:isOpen={isDeleteModalOpen}
    bind:isLoading={isDeletingAssistant}
    title={currentLocale ? $_('assistants.deleteModal.title', { default: 'Delete Assistant' }) : 'Delete Assistant'}
    message={currentLocale ? $_('assistants.deleteModal.confirmation', { values: { name: assistantToDeleteName || '' }, default: `Are you sure you want to delete the assistant "${assistantToDeleteName}"? This action cannot be undone.` }) : `Are you sure you want to delete the assistant "${assistantToDeleteName}"? This action cannot be undone.`}
    confirmText={currentLocale ? $_('assistants.deleteModal.confirmButton', { default: 'Delete' }) : 'Delete'}
    variant="danger"
    onconfirm={handleDeleteConfirm}
    oncancel={() => {
        isDeleteModalOpen = false;
        assistantToDeleteId = null;
        assistantToDeleteName = null;
        deleteError = ''; // Clear errors on close
    }}
/>

<!-- Notification Modal (replaces browser alert() dialogs) -->
<NotificationModal
    bind:isOpen={notification.isOpen}
    title={notification.title}
    message={notification.message}
    variant={notification.variant}
    onclose={() => { notification.isOpen = false; }}
/>

<!-- Loading state for detail view -->
{#if loadingDetail}
    <p>{currentLocale ? $_('assistants.loadingDetail') : 'Loading assistant details...'}</p>
{/if}
