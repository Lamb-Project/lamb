<script>
    import MoodleSettings from '$lib/components/admin/MoodleSettings.svelte';
    import TeamsSetting from '$lib/components/admin/TeamsSetting.svelte';
    import PublicationQuotas from '$lib/components/admin/PublicationQuotas.svelte';
    import { _ } from '$lib/i18n';
    import TokenDealerSettings from '$lib/components/admin/TokenDealerSettings.svelte';
    import AgentSettings from '$lib/components/aac/AgentSettings.svelte';
    import ContextWindows from '$lib/components/admin/ollama/ContextWindows.svelte';
    import { contextChoices } from '$lib/components/admin/ollama/windows';
    import { onMount, onDestroy } from 'svelte';
    import { page } from '$app/stores';
    import { goto } from '$app/navigation';
    import { base } from '$app/paths';
    // Shared axios instance: bearer-token auto-attach + global 401 redirect.
    // Replaces the raw axios import so a mid-session token expiry no longer
    // leaves the admin panel showing "Failed to fetch" banners. (#353, M4)
    import { apiAxios as axios } from '$lib/services/apiClient';
    import { isAxiosError } from 'axios';
    import { user } from '$lib/stores/userStore';
    import AssistantOverview from '$lib/components/admin/usage/AssistantOverview.svelte';
    import { _ as usageText } from '$lib/i18n';
    import AssistantSharingModal from '$lib/components/assistants/AssistantSharingModal.svelte';
    import OrgApiAccessSettings from '$lib/components/admin/OrgApiAccessSettings.svelte';
    import CreatorImageAccess from '$lib/components/admin/CreatorImageAccess.svelte';
    import OrgImageSettings from '$lib/components/admin/OrgImageSettings.svelte';
    import OrgMediaSettings from '$lib/components/admin/OrgMediaSettings.svelte';
    import OrgAdminKeys from '$lib/components/admin/OrgAdminKeys.svelte';
    import ServiceLog from '$lib/components/admin/ServiceLog.svelte';
    import OrgCreatorCodes from '$lib/components/admin/OrgCreatorCodes.svelte';
    import LtiAccessSettings from '$lib/components/admin/LtiAccessSettings.svelte';
    import LtiCreatorSettings from '$lib/components/admin/LtiCreatorSettings.svelte';
    import Pagination from '$lib/components/common/Pagination.svelte';
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    // BulkUserImport component not yet implemented
    // import BulkUserImport from '$lib/components/admin/BulkUserImport.svelte';
    import * as adminService from '$lib/services/adminService';
    import { processListData } from '$lib/utils/listHelpers';
    import { getConfig, getLambApiUrl } from '$lib/config';
    import LibraryPlugins from '$lib/components/admin/LibraryPlugins.svelte';
    
    // Import shared admin components
    import UserForm from '$lib/components/admin/shared/UserForm.svelte';
    import ChangePasswordModal from '$lib/components/admin/shared/ChangePasswordModal.svelte';
    import UserActionModal from '$lib/components/admin/shared/UserActionModal.svelte';
    import { beginTakeover } from '$lib/session/takeover';
    import { takeoverText, fill } from '$lib/utils/takeoverText';
    import { locale as takeoverLocale, _ as modelText } from 'svelte-i18n';

    // Svelte owns the store subscription for the lifetime of this page.
    const userData = $derived($user);

    // Track mount status so async fetches that resolve after the user
    // navigates away don't write state to a destroyed component. (#353, M4)
    let isMounted = true;

    // API base URL
    const API_BASE = '/creator/admin';

    // State variables
    let currentView = $state('dashboard');
    let isLoading = $state(false);
    /** @type {string | null} */
    let error = $state(null);

    // Refresh the aggregate after the sharing editor saves a change.
    let assistantRefresh = $state(0);
    let showSharingModal = $state(false);
    /** @type {any} */
    let modalAssistant = $state(null); // Assistant being shared in modal

    // Dashboard data
    /** @type {any} */
    let dashboardData = $state(null);
    let isLoadingDashboard = $state(false);

    // User management state
    /** @type {any[]} */
    let orgUsers = $state([]); // All users (unfiltered)
    /** @type {any[]} */
    let displayUsers = $state([]); // Filtered/paginated users for display
    let isLoadingUsers = $state(false);
    let usersLoaded = $state(false); // Track if users have been loaded at least once
    /** @type {string | null} */
    let usersError = $state(null);
    
    // Pagination state for users
    let usersPage = $state(1);
    let usersPerPage = $state(25);
    let usersTotalPages = $state(1);
    let usersTotalItems = $state(0);
    
    // Filter state for users
    let usersSearchQuery = $state('');
    let usersFilterUserType = $state('all'); // 'all', 'creator', 'lti_creator', 'end_user'
    let usersFilterStatus = $state('all'); // 'all', 'enabled', 'disabled'
    let usersSortBy = $state('id'); // 'id', 'name', 'email'
    let usersSortOrder = $state('asc'); // 'asc', 'desc'
    
    // Bulk selection state
    let selectedUsers = $state(/** @type {number[]} */ ([]));

    // Create user modal state
    let isCreateUserModalOpen = $state(false);
    let newUser = $state({
        email: '',
        name: '',
        password: '',
        enabled: undefined,
        user_type: '' // 'creator' or 'end_user'
    });
    let isCreatingUser = $state(false);
    /** @type {string | null} */
    let createUserError = $state(null);
    let createUserSuccess = $state(false);

    // Change password modal state
    let isChangePasswordModalOpen = $state(false);
    let passwordChangeData = $state({
        user_id: null,
        user_name: '',
        user_email: '',
        new_password: ''
    });
    let isChangingPassword = $state(false);
    /** @type {string | null} */
    let changePasswordError = $state(null);
    let changePasswordSuccess = $state(false);

    // Delete user modal state (now used for disable)
    let isDeleteUserModalOpen = $state(false);
    let userToDelete = $state(null);
    let isDeletingUser = $state(false);
    /** @type {string | null} */
    let deleteUserError = $state(null);
    
    // Single user enable/disable modal states
    let showSingleUserDisableModal = $state(false);
    let showSingleUserEnableModal = $state(false);
    /** @type {any} */
    let userToToggle = $state(null);
    let isTogglingUser = $state(false);
    /** @type {string | null} */
    let toggleUserError = $state(null);
    
    // Bulk enable/disable modal states
    let isBulkDisableModalOpen = $state(false);
    let isBulkEnableModalOpen = $state(false);
    let isBulkProcessing = $state(false);
    /** @type {string | null} */
    let bulkActionError = $state(null);

    // Settings state
    /** @type {any} */
    let signupSettings = $state({
        signup_enabled: false,
        signup_key: '',
        signup_key_masked: false
    });
    /** @param {string} key @param {string} fallback */
    function modelLabel(key, fallback) {
        return $takeoverLocale ? $modelText('admin.modelDefaults.' + key, { default: fallback }) : fallback;
    }

    /** @type {any} */
    let apiSettings = $state({
        openai_api_key_set: false,
        openai_base_url: 'https://api.openai.com/v1',
        ollama_base_url: 'http://localhost:11434',
        available_models: [],
        model_limits: {},
        api_endpoints: {}
    });
    let apiSettingsLoaded = $state(false);
    let isLoadingApiSettings = $state(false);
    let isSavingApiSettings = $state(false);
    /** @type {string | null} */
    let apiSettingsError = $state(null);
    let apiSettingsSuccess = $state(false);
    let isLoadingSettings = $state(false);
    /** @type {string | null} */
    let settingsError = $state(null);
    
    // Signup settings specific errors and success
    /** @type {string | null} */
    let signupSettingsError = $state(null);
    let signupSettingsSuccess = $state(false);
    
    // Assistant defaults (org-scoped)
    /** @type {any} */
    let assistantDefaults = $state(null);
    /** @type {string} */
    let assistantDefaultsJson = $state('');
    let isLoadingAssistantDefaults = $state(false);
    /** @type {string | null} */
    let assistantDefaultsError = $state(null);
    let assistantDefaultsSuccess = $state(false);
    const assistantDefaultsPlaceholder = '{"connector":"openai","llm":"gpt-4o-mini","system_prompt":"..."}';

    // Settings sub-view navigation
    let settingsSubView = $state('general');

    // New settings for editing
    /** @type {any} */
    let newSignupSettings = $state({
        signup_enabled: false,
        signup_key: ''
    });
    /** @type {any} */
    let newApiSettings = $state({
        openai_api_key: '',
        openai_base_url: '',
        ollama_base_url: '',
        available_models: [],
        model_limits: {},
        selected_models: {},
        default_models: {},
        global_default_model: {provider: '', model: ''},
        small_fast_model: {provider: '', model: ''}
    });

    /** @type {import('$lib/components/admin/ollama/windows').Edits} */
    let windowEdits = $state({});
    const ollamaChoices = $derived(contextChoices(newApiSettings.selected_models?.ollama,
        apiSettings.ollama_context_windows, apiSettings.ollama_context_default, windowEdits));

    /** @param {string} name @param {string} value */
    function editWindow(name, value) {
        windowEdits = {...windowEdits, [name]: value};
        addPendingChange($modelText('ollamaWindows.changed'));
    }

    // KB settings state
    /** @type {any} */
    let kbSettings = $state({
        url: '',
        api_key_set: false,
        embedding_model: '',
        collection_defaults: {}
    });
    /** @type {any} */
    let newKbSettings = $state({
        url: '',
        api_key: '',
        embedding_model: '',
        embedding_api_key: '',
        collection_defaults: {
            chunk_size: 1000,
            chunk_overlap: 200
        }
    });
    let isLoadingKbSettings = $state(false);
    /** @type {string | null} */
    let kbSettingsError = $state(null);
    let kbSettingsSuccess = $state(false);
    /** @type {any} */
    let kbTestResult = $state(null);
    let isTesting = $state(false);
    /** @type {boolean} */
    let showKbAdvanced = $state(false);
    /** @type {boolean} */
    let showKbApiKey = $state(false);
    /** @type {boolean} */
    let showEmbeddingApiKey = $state(false);
    
    // KB server embeddings config state
    /** @type {any} */
    let kbEmbeddingsConfig = $state({
        vendor: '',
        model: '',
        api_endpoint: '',
        apikey_configured: false,
        apikey_masked: '',
        config_source: 'env'
    });
    let isLoadingKbEmbeddingsConfig = $state(false);
    /** @type {string | null} */
    let kbEmbeddingsConfigError = $state(null);
    let isUpdatingKbEmbeddingsConfig = $state(false);
    let showApplyToAllKbConfirmation = $state(false);
    let isApplyingToAllKb = $state(false);
    /** @type {string | null} */
    let applyToAllKbResult = $state(null);
    let applyToAllKbChecked = $state(false);
    let embeddingApiKeyOriginal = $state('');
    let embeddingApiKeyDirty = $state(false);
    
    // Reset KB embeddings config modal state
    let showResetKbConfigModal = $state(false);

    // Model selection modal state
    let isModelModalOpen = $state(false);
    /** @type {string} */
    let modalProviderName = $state('');
    /** @type {string[]} */
    let modalAvailableModels = $state([]);
    /** @type {string[]} */
    let modalEnabledModels = $state([]);
    /** @type {string[]} */
    let modalDisabledModels = $state([]);
    /** @type {string[]} */
    let selectedEnabledModels = $state([]);
    /** @type {string[]} */
    let selectedDisabledModels = $state([]);
    let enabledSearchTerm = $state('');
    let disabledSearchTerm = $state('');

    // Signup key display state
    let signupKey = $state('');
    let showSignupKey = $state(false);
    
    // --- LTI Activities State ---
    /**
     * @typedef {{
     *   id: number, status: string, resource_link_id: string, activity_name?: string,
     *   context_title?: string, context_id?: string, assistant_count?: number,
     *   owner_name?: string, owner_email?: string, configured_by_name?: string,
     *   configured_by_email?: string, chat_visibility_enabled?: boolean, created_at?: number
     * }} Activity
     */
    /** @type {Activity[]} */
    let ltiActivities = $state([]);
    let isLoadingLtiActivities = $state(false);
    /** @type {string | null} */
    let ltiActivitiesError = $state(null);
    /** @type {string | null} */
    let ltiActivitiesSuccess = $state(null);

    /** @param {unknown} err @param {string} fallback */
    function activityError(err, fallback) {
        const detail = isAxiosError(err) && err.response?.data?.detail;
        if (typeof detail === 'string' && detail.trim()) return detail;
        return err instanceof Error && err.message ? err.message : fallback;
    }

    async function fetchLtiActivities() {
        isLoadingLtiActivities = true;
        ltiActivitiesError = null;
        try {
            const token = localStorage.getItem('userToken');
            if (!token) throw new Error($_('organizationAdmin.errors.login'));
            const params = targetOrgSlug ? `?org=${targetOrgSlug}` : '';
            const url = getApiUrl(`/lti-activities${params}`);
            const response = await axios.get(url, {
                headers: { 'Authorization': `Bearer ${token}` }
            });
            ltiActivities = response.data.activities || [];
        } catch (err) {
            ltiActivitiesError = activityError(err, $_('organizationAdmin.errors.activities'));
        } finally {
            isLoadingLtiActivities = false;
        }
    }

    /** @param {Activity} activity */
    async function toggleActivityStatus(activity) {
        ltiActivitiesError = null;
        ltiActivitiesSuccess = null;
        const newStatus = activity.status === 'active' ? 'disabled' : 'active';
        try {
            const token = localStorage.getItem('userToken');
            if (!token) throw new Error($_('organizationAdmin.errors.login'));
            const params = targetOrgSlug ? `?org=${targetOrgSlug}` : '';
            await axios.put(getApiUrl(`/lti-activities/${activity.id}${params}`), 
                { status: newStatus },
                { headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' } }
            );
            // Update local state
            const idx = ltiActivities.findIndex(a => a.id === activity.id);
            if (idx >= 0) {
                ltiActivities[idx] = { ...ltiActivities[idx], status: newStatus };
                ltiActivities = [...ltiActivities]; // trigger reactivity
            }
            const name = activity.activity_name || activity.resource_link_id;
            ltiActivitiesSuccess = newStatus === 'active'
                ? $_('organizationAdmin.status.enabled', { values: { name } })
                : $_('organizationAdmin.status.disabled', { values: { name } });
            setTimeout(() => { ltiActivitiesSuccess = null; }, 3000);
        } catch (err) {
            ltiActivitiesError = activityError(err, $_('organizationAdmin.errors.activity'));
        }
    }

    // Target organization for system admin
    let targetOrgSlug = $state(null);

    // Change tracking for better UX
    let hasUnsavedChanges = $state(false);
    let pendingChanges = $state([]);

    // Model selection modal functions
    function openModelModal(providerName, availableModels) {
        modalProviderName = providerName;
        modalAvailableModels = [...availableModels];
        
        // Initialize enabled and disabled model lists
        const currentlyEnabled = newApiSettings.selected_models?.[providerName] || [];
        modalEnabledModels = [...currentlyEnabled];
        modalDisabledModels = availableModels.filter(model => !currentlyEnabled.includes(model));
        
        // Clear selections and search terms
        selectedEnabledModels = [];
        selectedDisabledModels = [];
        enabledSearchTerm = '';
        disabledSearchTerm = '';
        
        isModelModalOpen = true;
    }
    
    function closeModelModal() {
        isModelModalOpen = false;
    }
    
    function saveModelSelection() {
        // Update the main settings with the modal selections
        if (!newApiSettings.selected_models) {
            newApiSettings.selected_models = {};
        }
        newApiSettings.selected_models[modalProviderName] = [...modalEnabledModels];
        newApiSettings.selected_models = { ...newApiSettings.selected_models };

        // Ensure default model is valid after model changes
        if (!newApiSettings.default_models) {
            newApiSettings.default_models = {};
        }

        const currentDefault = newApiSettings.default_models[modalProviderName] || "";
        const enabledModels = newApiSettings.selected_models[modalProviderName] || [];

        if (currentDefault && !enabledModels.includes(currentDefault)) {
            // Current default is not in enabled models
            if (enabledModels.length > 0) {
                // Auto-select first enabled model as default
                newApiSettings.default_models[modalProviderName] = enabledModels[0];
                addPendingChange($_('organizationAdmin.changes.corrected', { values: { provider: modalProviderName } }));
            } else {
                // No models enabled, clear default
                newApiSettings.default_models[modalProviderName] = "";
            }
        } else if (!currentDefault && enabledModels.length > 0) {
            // No default set but models are enabled, auto-select first one
            newApiSettings.default_models[modalProviderName] = enabledModels[0];
            addPendingChange($_('organizationAdmin.changes.set', { values: { provider: modalProviderName } }));
        }

        // Ensure default_models is reactive
        newApiSettings.default_models = { ...newApiSettings.default_models };

        // Track this as a pending change
        addPendingChange($_('organizationAdmin.changes.selection', { values: { provider: modalProviderName } }));
        closeModelModal();
    }

    /** @param {string} status */
    function providerLabel(status) {
        switch (status) {
            case 'working': return $_('organizationAdmin.overview.working');
            case 'partial': return $_('organizationAdmin.overview.partial');
            case 'not_configured': return $_('organizationAdmin.overview.notSet');
            case 'error': return $_('common.error');
            case 'unknown': return $_('common.unknown');
            default: return status;
        }
    }

    // Change tracking functions
    function addPendingChange(description) {
        if (!pendingChanges.includes(description)) {
            pendingChanges = [...pendingChanges, description];
        }
        hasUnsavedChanges = true;
    }

    function clearPendingChanges() {
        pendingChanges = [];
        hasUnsavedChanges = false;
    }
    
    // Transfer functions for the modal
    function moveAllToEnabled() {
        modalEnabledModels = [...modalEnabledModels, ...modalDisabledModels];
        modalDisabledModels = [];
        selectedDisabledModels = [];
    }
    
    function moveSelectedToEnabled() {
        modalEnabledModels = [...modalEnabledModels, ...selectedDisabledModels];
        modalDisabledModels = modalDisabledModels.filter(model => !selectedDisabledModels.includes(model));
        selectedDisabledModels = [];
    }
    
    function moveSelectedToDisabled() {
        modalDisabledModels = [...modalDisabledModels, ...selectedEnabledModels];
        modalEnabledModels = modalEnabledModels.filter(model => !selectedEnabledModels.includes(model));
        selectedEnabledModels = [];
    }
    
    function moveAllToDisabled() {
        modalDisabledModels = [...modalDisabledModels, ...modalEnabledModels];
        modalEnabledModels = [];
        selectedEnabledModels = [];
    }

    // Helper functions
    function getAuthToken() {
        if (!userData || !userData.isLoggedIn || !userData.token) {
            console.error("No authentication token available. User must be logged in.");
            return null;
        }
        return userData.token;
    }

    /**
     * @param {string} endpoint
     */
    function getApiUrl(endpoint) {
        return `${API_BASE}${endpoint}`;
    }

    // Navigation functions
    function buildOrgAdminUrl(view) {
        const params = new URLSearchParams();
        if (targetOrgSlug) params.set('org', targetOrgSlug);
        params.set('view', view);
        return `${base}/org-admin?${params.toString()}`;
    }

    function showDashboard() {
        currentView = 'dashboard';
        goto(buildOrgAdminUrl('dashboard'), { replaceState: true });
        fetchDashboard();
    }

    function showUsers() {
        currentView = 'users';
        goto(buildOrgAdminUrl('users'), { replaceState: true });
        fetchUsers();
    }

    function showAssistants() {
        currentView = 'assistants';
        goto(buildOrgAdminUrl('assistants'), { replaceState: true });
    }

    function showLtiActivities() {
        currentView = 'lti-activities';
        goto(buildOrgAdminUrl('lti-activities'), { replaceState: true });
        if (ltiActivities.length === 0 && !isLoadingLtiActivities) {
            fetchLtiActivities();
        }
    }

    function showSettings() {
        currentView = 'settings';
        goto(buildOrgAdminUrl('settings'), { replaceState: true });
        fetchSettings();
    }

    // Dashboard functions
    async function fetchDashboard() {
        if (isLoadingDashboard) {
            console.log("Already loading dashboard, skipping duplicate request");
            return;
        }

        console.log("Fetching organization dashboard...");
        isLoadingDashboard = true;
        error = null;

        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = targetOrgSlug 
                ? getApiUrl(`/org-admin/dashboard?org=${targetOrgSlug}`)
                : getApiUrl('/org-admin/dashboard');
            console.log(`Fetching dashboard from: ${apiUrl}`);

            const response = await axios.get(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            if (!isMounted) return;
            console.log('Dashboard API Response:', response.data);
            dashboardData = response.data;
        } catch (err) {
            if (!isMounted) return;
            if (err instanceof Error && err.message.startsWith('Session expired')) return;
            console.error('Error fetching dashboard:', err);
            if (isAxiosError(err) && err.response?.status === 403) {
                error = $_('organizationAdmin.errors.denied');
            } else if (isAxiosError(err) && err.response?.data?.detail) {
                error = err.response.data.detail;
            } else if (err instanceof Error) {
                error = err.message;
            } else {
                error = $_('organizationAdmin.errors.dashboard');
            }
            dashboardData = null;
        } finally {
            if (isMounted) isLoadingDashboard = false;
        }
    }

    // Signup key functions
    async function fetchSignupKey() {
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const signupUrl = targetOrgSlug 
                ? getApiUrl(`/org-admin/settings/signup?org=${targetOrgSlug}`)
                : getApiUrl('/org-admin/settings/signup');
            const response = await axios.get(signupUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            signupKey = response.data.signup_key || '';
        } catch (err) {
            console.error('Error fetching signup key:', err);
            signupKey = '';
        }
    }

    function toggleSignupKeyVisibility() {
        if (!showSignupKey && !signupKey) {
            // Fetch the key when showing for the first time
            fetchSignupKey();
        }
        showSignupKey = !showSignupKey;
    }

    // User management functions
    async function fetchUsers() {
        if (isLoadingUsers) {
            console.log("Already loading users, skipping duplicate request");
            return;
        }

        console.log("Fetching organization users...");
        isLoadingUsers = true;
        usersError = null;

        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = targetOrgSlug 
                ? getApiUrl(`/org-admin/users?org=${targetOrgSlug}`)
                : getApiUrl('/org-admin/users');
            console.log(`Fetching users from: ${apiUrl}`);

            const response = await axios.get(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            if (!isMounted) return;
            console.log('Users API Response:', response.data);
            orgUsers = response.data || [];
            console.log(`Fetched ${orgUsers.length} users`);
            usersLoaded = true; // Mark as loaded even if empty
            applyUsersFilters(); // Apply filters and pagination
        } catch (err) {
            if (!isMounted) return;
            if (err instanceof Error && err.message.startsWith('Session expired')) return;
            console.error('Error fetching users:', err);
            if (isAxiosError(err) && err.response?.status === 403) {
                usersError = $_('organizationAdmin.errors.denied');
            } else if (isAxiosError(err) && err.response?.data?.detail) {
                usersError = err.response.data.detail;
            } else if (err instanceof Error) {
                usersError = err.message;
            } else {
                usersError = $_('organizationAdmin.errors.users');
            }
            orgUsers = [];
            usersLoaded = true; // Mark as loaded even on error to prevent infinite loops
        } finally {
            if (isMounted) isLoadingUsers = false;
        }
    }
    
    // Apply filters, sorting, and pagination to users
    function applyUsersFilters() {
        // Build filters object
        /** @type {Record<string, any>} */
        const filters = {};
        
        // Filter by user type
        if (usersFilterUserType !== 'all') {
            if (usersFilterUserType === 'lti_creator') {
                filters.auth_provider = 'lti_creator';
            } else if (usersFilterUserType === 'creator') {
                // Regular creators (not LTI)
                filters.user_type = 'creator';
                filters.exclude_auth_provider = 'lti_creator';
            } else {
                filters.user_type = usersFilterUserType;
            }
        }
        
        // Filter by enabled status
        if (usersFilterStatus === 'enabled') {
            filters.enabled = true;
        } else if (usersFilterStatus === 'disabled') {
            filters.enabled = false;
        }
        
        /** @type {any} */
        let result = processListData(orgUsers, {
            search: usersSearchQuery,
            searchFields: ['name', 'email'],
            filters: filters,
            sortBy: usersSortBy,
            sortOrder: usersSortOrder,
            page: usersPage,
            itemsPerPage: usersPerPage
        });
        
        displayUsers = result.items.map((/** @type {any} */ u) => ({...u, selected: selectedUsers.includes(u.id)}));
        usersTotalItems = result.filteredCount;
        usersTotalPages = result.totalPages;
        usersPage = result.currentPage;
    }
    
    // Users filter/sort/pagination event handlers
    function handleUsersSearchChange() {
        usersPage = 1;
        applyUsersFilters();
    }
    
    function handleUsersFilterChange() {
        usersPage = 1;
        applyUsersFilters();
    }
    
    function handleUsersSortChange() {
        applyUsersFilters();
    }
    
    function handleUsersPageChange(event) {
        usersPage = event.detail.page;
        applyUsersFilters();
    }
    
    function handleUsersPerPageChange(event) {
        usersPerPage = event.detail.itemsPerPage;
        usersPage = 1;
        applyUsersFilters();
    }
    
    // Sync selectedUsers with user.selected checkboxes
    $effect(() => {
        if (displayUsers && displayUsers.length > 0) {
            selectedUsers = displayUsers.filter(u => u.selected).map(u => u.id);
        }
    });

    // Create user functions
    function openCreateUserModal() {
        newUser = {
            email: '',
            name: '',
            password: '',
            enabled: undefined,
            user_type: ''
        };
        createUserError = null;
        createUserSuccess = false;
        isCreateUserModalOpen = true;
    }

    // User enable/disable functions - show modal first
    function toggleUserStatus(user) {
        // Prevent users from disabling themselves
        if (userData && userData.email === user.email && !user.enabled === false) {
            return;
        }
        
        userToToggle = user;
        toggleUserError = null;
        
        if (user.enabled) {
            showSingleUserDisableModal = true;
        } else {
            showSingleUserEnableModal = true;
        }
    }
    
    async function confirmToggleUserEnable() {
        if (!userToToggle) return;
        
        isTogglingUser = true;
        toggleUserError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = getApiUrl(`/org-admin/users/${userToToggle.id}?org=${targetOrgSlug}`);
            console.log(`Enabling user ${userToToggle.email} at: ${apiUrl}`);

            const response = await axios.put(apiUrl, {
                enabled: true
            }, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            console.log('User enable response:', response.data);

            // Refresh the users list from the server
            await fetchUsers();
            
            showSingleUserEnableModal = false;
            userToToggle = null;

        } catch (err) {
            console.error('Error enabling user:', err);
            
            let errorMessage = $_('organizationAdmin.errors.enable');
            if (isAxiosError(err) && err.response?.data?.detail) {
                errorMessage = err.response.data.detail;
            } else if (err instanceof Error) {
                errorMessage = err.message;
            }
            
            toggleUserError = errorMessage;
        } finally {
            isTogglingUser = false;
        }
    }
    
    async function confirmToggleUserDisable() {
        if (!userToToggle) return;
        
        isTogglingUser = true;
        toggleUserError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = getApiUrl(`/org-admin/users/${userToToggle.id}?org=${targetOrgSlug}`);
            console.log(`Disabling user ${userToToggle.email} at: ${apiUrl}`);

            const response = await axios.put(apiUrl, {
                enabled: false
            }, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            console.log('User disable response:', response.data);

            // Refresh the users list from the server
            await fetchUsers();
            
            showSingleUserDisableModal = false;
            userToToggle = null;

        } catch (err) {
            console.error('Error disabling user:', err);
            
            let errorMessage = $_('organizationAdmin.errors.disable');
            if (isAxiosError(err) && err.response?.data?.detail) {
                errorMessage = err.response.data.detail;
            } else if (err instanceof Error) {
                errorMessage = err.message;
            }
            
            toggleUserError = errorMessage;
        } finally {
            isTogglingUser = false;
        }
    }
    
    function closeSingleUserModal() {
        showSingleUserDisableModal = false;
        showSingleUserEnableModal = false;
        userToToggle = null;
        toggleUserError = null;
    }

    // --- Sharing Permission Functions ---
    
    function getUserCanShare(user) {
        // Get user's can_share permission from user_config
        const config = user.user_config || {};
        const userConfig = typeof config === 'string' ? JSON.parse(config || '{}') : config;
        return userConfig.can_share !== false; // Default to true
    }

    async function toggleUserSharingPermission(user, canShare) {
        // Toggle user's ability to share assistants (admin only)
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const response = await axios.put(
                `${getLambApiUrl(`/creator/lamb/assistant-sharing/user-permission/${user.id}`)}?can_share=${canShare}`,
                {},
                {
                    headers: {
                        'Authorization': `Bearer ${token}`
                    }
                }
            );

            console.log('Updated user sharing permission:', response.data);

            // Update local state directly — no need to reload all users
            const userIndex = orgUsers.findIndex(u => u.id === user.id);
            if (userIndex !== -1) {
                const config = orgUsers[userIndex].user_config || {};
                const userConfig = typeof config === 'string' ? JSON.parse(config || '{}') : config;
                userConfig.can_share = canShare;
                orgUsers[userIndex].user_config = userConfig;
                orgUsers = [...orgUsers]; // Trigger Svelte reactivity
            }

        } catch (err) {
            console.error('Error updating sharing permission:', err);
            
            let errorMessage = $_('organizationAdmin.errors.sharing');
            if (isAxiosError(err) && err.response?.data?.detail) {
                errorMessage = err.response.data.detail;
            } else if (err instanceof Error) {
                errorMessage = err.message;
            }
            
            console.error(errorMessage);
            // Local state wasn't modified, so the checkbox naturally stays at its previous value.
            // No need to reload — just show the error.
        }
    }
    
    // Bulk enable/disable functions
    function openBulkDisableModal() {
        if (selectedUsers.length === 0) return;
        isBulkDisableModalOpen = true;
        bulkActionError = null;
    }
    
    function closeBulkDisableModal() {
        isBulkDisableModalOpen = false;
        bulkActionError = null;
    }
    
    function openBulkEnableModal() {
        if (selectedUsers.length === 0) return;
        isBulkEnableModalOpen = true;
        bulkActionError = null;
    }
    
    function closeBulkEnableModal() {
        isBulkEnableModalOpen = false;
        bulkActionError = null;
    }
    
    async function confirmBulkDisable() {
        if (selectedUsers.length === 0) return;
        
        isBulkProcessing = true;
        bulkActionError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }
            
            const result = await adminService.disableOrgUsersBulk(token, selectedUsers, targetOrgSlug);
            
            if (result.success) {
                console.log(`Bulk disable: ${result.disabled} users disabled`);
                // Refresh user list
                await fetchUsers();
                // Clear selection
                selectedUsers = [];
                closeBulkDisableModal();
            } else {
                throw new Error(result.message || $_('organizationAdmin.errors.disableUsers'));
            }
        } catch (err) {
            console.error('Error in bulk disable:', err);
            bulkActionError = err instanceof Error ? err.message : $_('organizationAdmin.errors.disableUsers');
        } finally {
            isBulkProcessing = false;
        }
    }
    
    async function confirmBulkEnable() {
        if (selectedUsers.length === 0) return;
        
        isBulkProcessing = true;
        bulkActionError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }
            
            const result = await adminService.enableOrgUsersBulk(token, selectedUsers, targetOrgSlug);
            
            if (result.success) {
                console.log(`Bulk enable: ${result.enabled} users enabled`);
                // Refresh user list
                await fetchUsers();
                // Clear selection
                selectedUsers = [];
                closeBulkEnableModal();
            } else {
                throw new Error(result.message || $_('organizationAdmin.errors.enableUsers'));
            }
        } catch (err) {
            console.error('Error in bulk enable:', err);
            bulkActionError = err instanceof Error ? err.message : $_('organizationAdmin.errors.enableUsers');
        } finally {
            isBulkProcessing = false;
        }
    }

    // User delete function
    function openDeleteUserModal(user) {
        // Prevent users from deleting themselves
        if (userData && userData.email === user.email) {
            return;
        }
        
        userToDelete = user;
        deleteUserError = null;
        isDeleteUserModalOpen = true;
    }

    function closeDeleteUserModal() {
        isDeleteUserModalOpen = false;
        userToDelete = null;
        deleteUserError = null;
        isDeletingUser = false;
    }

    async function confirmDeleteUser() {
        // This function now DISABLES the user instead of deleting
        if (!userToDelete) return;

        isDeletingUser = true;
        deleteUserError = null;

        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = getApiUrl(`/org-admin/users/${userToDelete.id}`);
            console.log(`Disabling user ${userToDelete.email} at: ${apiUrl}`);

            // Update to disable the user instead of deleting
            const response = await axios.put(apiUrl, {
                enabled: false
            }, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            console.log('User disable response:', response.data);

            // Update the user in the local list
            const userIndex = orgUsers.findIndex(u => u.id === userToDelete.id);
            if (userIndex !== -1) {
                orgUsers[userIndex].enabled = false;
                orgUsers = [...orgUsers]; // Trigger reactivity
                applyUsersFilters(); // Re-apply filters
            }

            // Close modal
            closeDeleteUserModal();

        } catch (err) {
            console.error('Error disabling user:', err);
            
            let errorMessage = $_('organizationAdmin.errors.disable');
            if (isAxiosError(err) && err.response?.data?.detail) {
                errorMessage = err.response.data.detail;
            } else if (err instanceof Error) {
                errorMessage = err.message;
            }
            
            deleteUserError = errorMessage;
        } finally {
            isDeletingUser = false;
        }
    }

    // NOTE: Bulk enable/disable actions now use modal-based approach
    // See openBulkEnableModal/openBulkDisableModal and confirmBulkEnable/confirmBulkDisable

    function closeCreateUserModal() {
        isCreateUserModalOpen = false;
        createUserError = null;
        createUserSuccess = false;
    }

    // Change password functions
    function openChangePasswordModal(user) {
        passwordChangeData = {
            user_id: user.id,
            user_name: user.name,
            user_email: user.email,
            new_password: ''
        };
        changePasswordError = null;
        changePasswordSuccess = false;
        isChangePasswordModalOpen = true;
    }

    function closeChangePasswordModal() {
        isChangePasswordModalOpen = false;
        changePasswordError = null;
        changePasswordSuccess = false;
    }

    async function handleChangePassword(e) {
        e.preventDefault();

        // Basic form validation
        if (!passwordChangeData.new_password) {
            changePasswordError = $_('organizationAdmin.errors.enterPassword');
            return;
        }

        if (passwordChangeData.new_password.length < 8) {
            changePasswordError = $_('organizationAdmin.errors.passwordLength');
            return;
        }

        changePasswordError = null;
        isChangingPassword = true;

        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = getApiUrl(`/org-admin/users/${passwordChangeData.user_id}/password?org=${targetOrgSlug}`);
            console.log(`Changing password for user ${passwordChangeData.user_email} at: ${apiUrl}`);

            const response = await axios.post(apiUrl, {
                new_password: passwordChangeData.new_password
            }, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            console.log('Change password response:', response.data);

            changePasswordSuccess = true;
            // Wait 1.5 seconds to show success message, then close modal
            setTimeout(() => {
                closeChangePasswordModal();
            }, 1500);

        } catch (err) {
            console.error('Error changing password:', err);

            let errorMessage = $_('organizationAdmin.errors.password');
            if (isAxiosError(err) && err.response?.data?.detail) {
                errorMessage = err.response.data.detail;
            } else if (err instanceof Error) {
                errorMessage = err.message;
            }

            changePasswordError = errorMessage;
        } finally {
            isChangingPassword = false;
        }
    }

    /**
     * @param {SubmitEvent} e
     */
    async function handleCreateUser(e) {
        e.preventDefault();

        // Read values directly from DOM via FormData (more reliable with automated testing)
        const form = /** @type {HTMLFormElement} */ (e.target);
        const formDataObj = new FormData(form);
        const email = /** @type {string} */ (formDataObj.get('email') || '').toString().trim();
        const name = /** @type {string} */ (formDataObj.get('name') || '').toString().trim();
        const password = /** @type {string} */ (formDataObj.get('password') || '').toString();
        const userType = /** @type {string} */ (formDataObj.get('user_type') || 'creator').toString();
        const enabled = formDataObj.get('enabled') === 'on';

        // Basic form validation
        if (!email || !name || !password) {
            createUserError = $_('organizationAdmin.errors.requiredFields');
            return;
        }

        if (!email.includes('@')) {
            createUserError = $_('organizationAdmin.errors.email');
            return;
        }

        createUserError = null;
        isCreatingUser = true;

        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = getApiUrl(`/org-admin/users?org=${targetOrgSlug}`);
            console.log(`Creating user at: ${apiUrl}`);

            const response = await axios.post(apiUrl, {
                email: email,
                name: name,
                password: password,
                enabled: enabled,
                user_type: userType
            }, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            console.log('Create user response:', response.data);

            createUserSuccess = true;
            // Wait 1.5 seconds to show success message, then close modal and refresh list
            setTimeout(() => {
                closeCreateUserModal();
                fetchUsers(); // Refresh the users list
            }, 1500);

        } catch (err) {
            console.error('Error creating user:', err);
            if (isAxiosError(err) && err.response?.status === 403) {
                createUserError = $_('organizationAdmin.errors.denied');
            } else if (isAxiosError(err) && err.response?.data?.detail) {
                createUserError = err.response.data.detail;
            } else if (err instanceof Error) {
                createUserError = err.message;
            } else {
                createUserError = $_('organizationAdmin.errors.create');
            }
        } finally {
            isCreatingUser = false;
        }
    }

    /** @param {import('$lib/components/admin/usage/usage').Summary} assistant */
    function openAssistantSharingModal(assistant) {
        modalAssistant = assistant;
        showSharingModal = true;
    }

    function closeAssistantSharingModal() {
        showSharingModal = false;
        modalAssistant = null;
    }

    function handleSharingModalSaved() {
        assistantRefresh += 1;
    }

    function formatDate(timestamp) {
        if (!timestamp) return 'N/A';
        return new Date(timestamp * 1000).toLocaleDateString();
    }

    // Settings functions
    
    /**
     * Validate signup key format
     * @param {string} signupKey - The signup key to validate
     * @returns {{ valid: boolean, error: string | null }} Validation result
     */
    function validateSignupKey(signupKey) {
        if (!signupKey || signupKey.trim().length === 0) {
            return { valid: false, error: $_('organizationAdmin.errors.required') };
        }
        
        const trimmedKey = signupKey.trim();
        
        // Check minimum length
        if (trimmedKey.length < 8) {
            return { valid: false, error: $_('organizationAdmin.errors.short') };
        }
        
        // Check maximum length
        if (trimmedKey.length > 64) {
            return { valid: false, error: $_('organizationAdmin.errors.long') };
        }
        
        // Check allowed characters (alphanumeric, hyphens, underscores)
        if (!/^[a-zA-Z0-9_-]+$/.test(trimmedKey)) {
            return { valid: false, error: $_('organizationAdmin.errors.characters') };
        }
        
        // Check that it doesn't start or end with hyphen or underscore
        if (trimmedKey.startsWith('-') || trimmedKey.startsWith('_') || 
            trimmedKey.endsWith('-') || trimmedKey.endsWith('_')) {
            return { valid: false, error: $_('organizationAdmin.errors.ends') };
        }
        
        return { valid: true, error: null };
    }
    
    async function fetchSettings() {
        if (isLoadingSettings) {
            console.log("Already loading settings, skipping duplicate request");
            return;
        }

        console.log("Fetching organization settings...");
        isLoadingSettings = true;
        settingsError = null;

        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            // Fetch signup settings (for General tab)
            const signupUrl = targetOrgSlug 
                ? getApiUrl(`/org-admin/settings/signup?org=${targetOrgSlug}`)
                : getApiUrl('/org-admin/settings/signup');
            const signupResponse = await axios.get(signupUrl, {
                headers: { 'Authorization': `Bearer ${token}` }
            });

            if (!isMounted) return;
            signupSettings = signupResponse.data;

            // Initialize signup edit form
            newSignupSettings = {
                signup_enabled: signupSettings.signup_enabled,
                signup_key: signupSettings.signup_key || ''
            };

            // Don't fetch dashboard data on initial settings load
            // It will be loaded when needed (contains slow API tests)

        } catch (err) {
            if (!isMounted) return;
            if (err instanceof Error && err.message.startsWith('Session expired')) return;
            console.error('Error fetching settings:', err);
            if (isAxiosError(err) && err.response?.status === 403) {
                settingsError = $_('organizationAdmin.errors.denied');
            } else if (isAxiosError(err) && err.response?.data?.detail) {
                settingsError = err.response.data.detail;
            } else if (err instanceof Error) {
                settingsError = err.message;
            } else {
                settingsError = $_('organizationAdmin.errors.settings');
            }
        } finally {
            if (isMounted) isLoadingSettings = false;
        }
    }

    // Assistant defaults helpers
    function getTargetSlug() {
        // Prefer explicit target from URL; otherwise use dashboard data
        if (targetOrgSlug) return targetOrgSlug;
        return dashboardData?.organization?.slug || null;
    }

    async function fetchAssistantDefaults() {
        if (isLoadingAssistantDefaults) return;
        isLoadingAssistantDefaults = true;
        assistantDefaultsError = null;
        assistantDefaultsSuccess = false;
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            // Determine target organization slug
            let slug = getTargetSlug();
            if (!slug) {
                // Ensure dashboard is loaded to get slug
                await fetchDashboard();
                slug = getTargetSlug();
            }
            if (!slug) throw new Error($_('organizationAdmin.errors.organization'));

            const url = getApiUrl(`/organizations/${slug}/assistant-defaults`);
            const response = await axios.get(url, {
                headers: { 'Authorization': `Bearer ${token}` }
            });
            assistantDefaults = response.data || {};
            assistantDefaultsJson = JSON.stringify(assistantDefaults, null, 2);
        } catch (err) {
            console.error('Error fetching assistant defaults:', err);
            if (isAxiosError(err) && err.response?.data?.detail) {
                assistantDefaultsError = err.response.data.detail;
            } else if (err instanceof Error) {
                assistantDefaultsError = err.message;
            } else {
                assistantDefaultsError = $_('organizationAdmin.errors.loadDefaults');
            }
        } finally {
            isLoadingAssistantDefaults = false;
        }
    }

    async function updateAssistantDefaults() {
        assistantDefaultsError = null;
        assistantDefaultsSuccess = false;
        try {
            const token = getAuthToken();
            if (!token) throw new Error($_('organizationAdmin.errors.login'));

            let parsed;
            try {
                parsed = JSON.parse(assistantDefaultsJson || '{}');
                if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
                    throw new Error($_('organizationAdmin.errors.json'));
                }
            } catch (e) {
                throw new Error($_('organizationAdmin.errors.invalidJson', { values: { reason: e instanceof Error ? e.message : $_('organizationAdmin.errors.parse') } }));
            }

            // Determine target organization slug
            let slug = getTargetSlug();
            if (!slug) {
                // Ensure dashboard is loaded to get slug
                await fetchDashboard();
                slug = getTargetSlug();
            }
            if (!slug) throw new Error($_('organizationAdmin.errors.organization'));

            const putUrl = getApiUrl(`/organizations/${slug}/assistant-defaults`);
            await axios.put(putUrl, parsed, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            assistantDefaults = parsed;
            assistantDefaultsSuccess = true;
            addPendingChange($_('organizationAdmin.changes.assistant'));
        } catch (err) {
            if (isAxiosError(err) && typeof err.response?.data?.detail === 'string') {
                assistantDefaultsError = err.response.data.detail;
            } else if (err instanceof Error) {
                assistantDefaultsError = err.message;
            } else {
                assistantDefaultsError = $_('organizationAdmin.errors.saveDefaults');
            }
        }
    }

    // API Settings function
    async function fetchApiSettings() {
        isLoadingApiSettings = true;
        apiSettingsLoaded = false;
        apiSettingsError = null;
        apiSettingsSuccess = false;
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            // Fetch API settings
            const apiUrl = targetOrgSlug 
                ? getApiUrl(`/org-admin/settings/api?org=${targetOrgSlug}`)
                : getApiUrl('/org-admin/settings/api');
            const apiResponse = await axios.get(apiUrl, {
                headers: { 'Authorization': `Bearer ${token}` }
            });

            apiSettings = apiResponse.data;
            windowEdits = {};

            // Initialize API edit form
            newApiSettings = {
                openai_api_key: '',
                openai_base_url: apiSettings.openai_base_url_is_default ? '' : apiSettings.openai_base_url,
                ollama_base_url: apiSettings.ollama_base_url || 'http://localhost:11434',
                available_models: Array.isArray(apiSettings.available_models) ? [...apiSettings.available_models] : [],
                model_limits: { ...(apiSettings.model_limits || {}) },
                selected_models: { ...(apiSettings.selected_models || {}) },
                default_models: { ...(apiSettings.default_models || {}) },
                global_default_model: apiSettings.global_default_model || {provider: '', model: ''},
                small_fast_model: apiSettings.small_fast_model || {provider: '', model: ''}
            };

            // Auto-initialize default models for providers that have enabled models but no default set
            if (newApiSettings.selected_models) {
                for (const [providerName, enabledModels] of Object.entries(newApiSettings.selected_models)) {
                    if (enabledModels && enabledModels.length > 0 && !newApiSettings.default_models[providerName]) {
                        // No default set, auto-select first enabled model
                        newApiSettings.default_models[providerName] = enabledModels[0];
                    }
                }
            }
            apiSettingsLoaded = true;
            return true;
        } catch (err) {
            apiSettingsError = $_('organizationAdmin.errors.loadApi');
            return false;
        } finally {
            isLoadingApiSettings = false;
        }
    }

    // KB Settings functions
    async function fetchKbSettings() {
        isLoadingKbSettings = true;
        kbSettingsError = null;
        kbSettingsSuccess = false;
        kbTestResult = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            const params = targetOrgSlug ? `?org=${targetOrgSlug}` : '';
            const response = await axios.get(getApiUrl(`/org-admin/settings/kb${params}`), {
                headers: { 'Authorization': `Bearer ${token}` }
            });
            
            kbSettings = response.data;
            newKbSettings = {
                url: kbSettings.url || '',
                api_key: '', // Never populate with actual key
                embedding_model: kbSettings.embedding_model || '',
                embedding_api_key: '', // Will be populated from KB server config
                collection_defaults: kbSettings.collection_defaults || {
                    chunk_size: 1000,
                    chunk_overlap: 200
                }
            };
            
            // Fetch embeddings config from KB server
            await fetchKbEmbeddingsConfig();
        } catch (err) {
            console.error('Error fetching KB settings:', err);
            if (isAxiosError(err) && err.response?.data?.detail) {
                kbSettingsError = err.response.data.detail;
            } else if (err instanceof Error) {
                kbSettingsError = err.message;
            } else {
                kbSettingsError = 'Failed to fetch KB settings.';
            }
        } finally {
            isLoadingKbSettings = false;
        }
    }

    async function testKbConnection() {
        isTesting = true;
        kbTestResult = null;
        
        if (!newKbSettings.url) {
            kbTestResult = {
                success: false,
                message: 'Please enter a KB server URL'
            };
            isTesting = false;
            return;
        }
        
        // Use existing API key if not changed (allow testing current config)
        const apiKeyToTest = newKbSettings.api_key || 'USE_EXISTING';
        
        if (apiKeyToTest === 'USE_EXISTING' && !kbSettings.api_key_set) {
            kbTestResult = {
                success: false,
                message: 'Please enter an API key or configure one first'
            };
            isTesting = false;
            return;
        }
        
        try {
            const token = getAuthToken();
            const params = targetOrgSlug ? `?org=${targetOrgSlug}` : '';
            const response = await axios.post(
                getApiUrl(`/org-admin/settings/kb/test${params}`),
                {
                    url: newKbSettings.url,
                    api_key: apiKeyToTest
                },
                {
                    headers: {
                        'Authorization': `Bearer ${token}`,
                        'Content-Type': 'application/json'
                    }
                }
            );
            
            kbTestResult = response.data;
        } catch (err) {
            console.error('Error testing KB connection:', err);
            if (isAxiosError(err) && err.response?.data) {
                kbTestResult = err.response.data;
            } else {
                kbTestResult = {
                    success: false,
                    message: err instanceof Error ? err.message : 'Test failed'
                };
            }
        } finally {
            isTesting = false;
        }
    }

    async function updateKbSettings() {
        kbSettingsError = null;
        kbSettingsSuccess = false;
        kbTestResult = null;
        
        // Test connection first (mandatory)
        await testKbConnection();
        
        if (!kbTestResult || !kbTestResult.success) {
            kbSettingsError = 'Connection test failed. Please fix configuration before saving.';
            return;
        }
        
        try {
            const token = getAuthToken();
            const params = targetOrgSlug ? `?org=${targetOrgSlug}` : '';
            
            const payload = {
                url: newKbSettings.url,
                embedding_model: newKbSettings.embedding_model || null,
                collection_defaults: newKbSettings.collection_defaults || null
            };
            
            // Only include API key if it was changed
            if (newKbSettings.api_key) {
                payload.api_key = newKbSettings.api_key;
            }
            
            await axios.put(
                getApiUrl(`/org-admin/settings/kb${params}`),
                payload,
                {
                    headers: {
                        'Authorization': `Bearer ${token}`,
                        'Content-Type': 'application/json'
                    }
                }
            );
            
            kbSettingsSuccess = true;
            addPendingChange('KB server settings updated');
            
            // Preserve the API key that was just saved (if any) before reloading
            const savedApiKey = newKbSettings.api_key;
            
            // Reload to refresh api_key_set status
            await fetchKbSettings();
            
            // If we just saved an API key, preserve it in the form (user can see what they entered)
            // Note: We don't show the actual saved key from server (security), but preserve what user typed
            if (savedApiKey) {
                newKbSettings.api_key = savedApiKey;
                showKbApiKey = true; // Auto-show the key they just entered
            }
        } catch (err) {
            console.error('Error updating KB settings:', err);
            if (isAxiosError(err) && err.response?.data?.detail) {
                kbSettingsError = err.response.data.detail;
            } else if (err instanceof Error) {
                kbSettingsError = err.message;
            } else {
                kbSettingsError = 'Failed to update KB settings.';
            }
        }
    }

        /**
     * Fetch the current embeddings configuration from the KB server
     */
    async function fetchKbEmbeddingsConfig() {
        isLoadingKbEmbeddingsConfig = true;
        kbEmbeddingsConfigError = null;

        try {
            if (!kbSettings.url) {
                kbEmbeddingsConfig = {
                    vendor: '',
                    model: '',
                    api_endpoint: '',
                    apikey_configured: false,
                    apikey_masked: '',
                    config_source: 'env'
                };
                return;
            }

            // Use LAMB backend proxy endpoint instead of calling KB server directly
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found');
            }

            const params = targetOrgSlug ? `?org=${targetOrgSlug}` : '';
            const response = await axios.get(getApiUrl(`/org-admin/settings/kb/embeddings-config${params}`), {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            kbEmbeddingsConfig = response.data;

            // Initialize embedding API key form field with masked key if configured
            if (kbEmbeddingsConfig.apikey_configured && kbEmbeddingsConfig.apikey_masked) {
                // Store the masked key for display purposes and dirty tracking
                newKbSettings.embedding_api_key = kbEmbeddingsConfig.apikey_masked;
                embeddingApiKeyOriginal = kbEmbeddingsConfig.apikey_masked;
            } else {
                // No key configured
                newKbSettings.embedding_api_key = '';
                embeddingApiKeyOriginal = '';
            }
            
            // Reset dirty state and checkbox when loading fresh config
            embeddingApiKeyDirty = false;
            applyToAllKbChecked = false;

        } catch (err) {
            console.error('Error fetching KB embeddings config:', err);
            // Don't show error to user - this is optional configuration
            kbEmbeddingsConfigError = null;
            kbEmbeddingsConfig = {
                vendor: '',
                model: '',
                api_endpoint: '',
                apikey_configured: false,
                apikey_masked: '',
                config_source: 'env'
            };
        } finally {
            isLoadingKbEmbeddingsConfig = false;
        }
    }

    /**
     * Update the embeddings configuration on the KB server
     */
    /**
     * Update the embeddings configuration on the KB server.
     * @param {{ applyToAll?: boolean }} [options]
     */
    async function updateKbEmbeddingsConfig({ applyToAll = false } = {}) {
        kbEmbeddingsConfigError = null;
        isUpdatingKbEmbeddingsConfig = true;

        try {
            if (!newKbSettings.url && !kbSettings.url) {
                throw new Error('KB server URL is not configured');
            }

            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            // Build payload with only provided fields
            /** @type {any} */
            const payload = {};

            if (newKbSettings.embedding_api_key &&
                newKbSettings.embedding_api_key !== kbEmbeddingsConfig.apikey_masked) {
                payload.apikey = newKbSettings.embedding_api_key;

                // Add flag to apply to all KB collections only after explicit confirmation
                if (applyToAll) {
                    payload.apply_to_all_kb = true;
                }
            }

            // Add other fields from current config to preserve them
            if (kbEmbeddingsConfig.vendor) {
                payload.vendor = kbEmbeddingsConfig.vendor;
            }
            if (kbEmbeddingsConfig.model) {
                payload.model = kbEmbeddingsConfig.model;
            }
            if (kbEmbeddingsConfig.api_endpoint) {
                payload.api_endpoint = kbEmbeddingsConfig.api_endpoint;
            }

            // Use LAMB backend proxy endpoint instead of calling KB server directly
            const params = targetOrgSlug ? `?org=${targetOrgSlug}` : '';
            const response = await axios.put(
                getApiUrl(`/org-admin/settings/kb/embeddings-config${params}`),
                payload,
                {
                    headers: {
                        'Authorization': `Bearer ${token}`,
                        'Content-Type': 'application/json'
                    }
                }
            );

            // Refresh the config to get updated state
            await fetchKbEmbeddingsConfig();

            // Capture bulk update result for UI display
            if (response.data?.bulk_update) {
                const bulk = response.data.bulk_update;
                applyToAllKbResult = `Updated ${bulk.updated} of ${bulk.total} collections`;
            } else {
                applyToAllKbResult = null;
            }

            // Show success message
            kbSettingsSuccess = true;
            
            // Handle bulk update results
            if (response.data?.bulk_update) {
                const bulkResult = response.data.bulk_update;
                const message = `KB server embeddings configuration updated. ` +
                    (bulkResult.updated > 0 
                        ? `Applied new API key to ${bulkResult.updated} of ${bulkResult.total} knowledge base collections.` 
                        : 'No existing collections needed updating.');
                addPendingChange(message);
            } else {
                addPendingChange('KB server embeddings configuration updated');
            }

            // Reset apply-to-all checkbox after a successful save
            applyToAllKbChecked = false;

            // Clear success message after 3 seconds
            setTimeout(() => {
                kbSettingsSuccess = false;
            }, 3000);

        } catch (err) {
            console.error('Error updating KB embeddings config:', err);
            if (isAxiosError(err) && err.response?.data?.detail) {
                kbEmbeddingsConfigError = err.response.data.detail;
            } else if (err instanceof Error) {
                kbEmbeddingsConfigError = err.message;
            } else {
                kbEmbeddingsConfigError = 'Failed to update embeddings configuration. Make sure the KB server is accessible.';
            }
        } finally {
            isUpdatingKbEmbeddingsConfig = false;
        }
    }

    async function saveKbEmbeddingsConfig() {
        // If user requested a bulk update, require explicit confirmation.
        if (applyToAllKbChecked && embeddingApiKeyDirty) {
            showApplyToAllKbConfirmation = true;
            return;
        }

        await updateKbEmbeddingsConfig({ applyToAll: false });
    }

    async function confirmApplyToAllKb() {
        showApplyToAllKbConfirmation = false;
        isApplyingToAllKb = true;
        try {
            await updateKbEmbeddingsConfig({ applyToAll: true });
        } finally {
            isApplyingToAllKb = false;
        }
    }

    function cancelApplyToAllKb() {
        showApplyToAllKbConfirmation = false;
    }

    async function updateSignupSettings() {
        // Reset error and success states
        signupSettingsError = null;
        signupSettingsSuccess = false;
        
        try {
            // Validate signup key if signup is enabled
            if (newSignupSettings.signup_enabled) {
                const validation = validateSignupKey(newSignupSettings.signup_key);
                if (!validation.valid) {
                    signupSettingsError = validation.error;
                    return;
                }
            }
            
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const signupUrl = targetOrgSlug 
                ? getApiUrl(`/org-admin/settings/signup?org=${targetOrgSlug}`)
                : getApiUrl('/org-admin/settings/signup');

            await axios.put(signupUrl, newSignupSettings, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            // Refresh settings
            await fetchSettings();
            
            // Show success message
            signupSettingsSuccess = true;
            
            // Clear success message after 3 seconds
            setTimeout(() => {
                signupSettingsSuccess = false;
            }, 3000);

        } catch (err) {
            console.error('Error updating signup settings:', err);
            
            // Display user-friendly error message
            if (isAxiosError(err)) {
                if (err.response?.data?.detail) {
                    signupSettingsError = err.response.data.detail;
                } else if (err.response?.status === 400) {
                    signupSettingsError = $_('organizationAdmin.errors.invalidSignup');
                } else if (err.response?.status === 403) {
                    signupSettingsError = $_('organizationAdmin.errors.denied');
                } else {
                    signupSettingsError = $_('organizationAdmin.errors.saveSignup');
                }
            } else if (err instanceof Error) {
                signupSettingsError = err.message;
            } else {
                signupSettingsError = $_('organizationAdmin.errors.saveSignup');
            }
        }
    }

    async function updateApiSettings() {
        if (!apiSettingsLoaded || isSavingApiSettings || ollamaChoices?.invalid) return;
        isSavingApiSettings = true;
        apiSettingsError = null;
        apiSettingsSuccess = false;
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error($_('organizationAdmin.errors.login'));
            }

            const apiUrl = targetOrgSlug 
                ? getApiUrl(`/org-admin/settings/api?org=${targetOrgSlug}`)
                : getApiUrl('/org-admin/settings/api');

            await axios.put(apiUrl, {...newApiSettings, ...ollamaChoices?.patch}, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });

            // Confirm the saved values can be read before reporting success.
            if (!(await fetchApiSettings())) {
                apiSettingsError = $_('organizationAdmin.errors.reloadApi');
                return;
            }
            clearPendingChanges();
            apiSettingsSuccess = true;
            
            // Clear capabilities cache so assistant form gets updated models
            if (typeof window !== 'undefined') {
                try {
                    const { assistantConfigStore } = await import('$lib/stores/assistantConfigStore');
                    assistantConfigStore.clearCache();
                    console.log('Cleared assistant capabilities cache after API settings update');
                } catch (cacheErr) {
                    console.warn('Could not clear capabilities cache:', cacheErr);
                }
            }

            // Refresh the provider status using the saved configuration.
            await fetchDashboard();
            // Success - data refreshed

        } catch (err) {
            apiSettingsError = $_('organizationAdmin.errors.saveApi');
        } finally {
            isSavingApiSettings = false;
        }
    }

    // Lifecycle
    onMount(() => {
        console.log("Organization admin page mounted");

        // Check if user is logged in
        if (!userData || !userData.isLoggedIn) {
            console.log("User not logged in, redirecting to login");
            goto(`${base}/auth`, { replaceState: true });
            return;
        }

        // Get view from URL params
        const urlView = $page.url.searchParams.get('view') || 'dashboard';
        currentView = urlView;
        if ($page.url.searchParams.get('section') === 'lti-creator') settingsSubView = 'lti-creator';
        if ($page.url.searchParams.get('section') === 'publication-quotas') settingsSubView = 'publication-quotas';

        // Get target organization from URL params (for system admin)
        targetOrgSlug = $page.url.searchParams.get('org');

        // Load initial data based on view
        // Always fetch dashboard data for the org header bar
        fetchDashboard();
        if (currentView === 'dashboard') {
            // dashboard already fetched above
        } else if (currentView === 'users') {
            fetchUsers();
        } else if (currentView === 'lti-activities') {
            fetchLtiActivities();
        } else if (currentView === 'settings') {
            fetchSettings();
        }
    });

    onDestroy(() => {
        console.log("Organization admin page unmounting");
        isMounted = false;
    });

    // Reactive statements to handle view changes
    $effect(() => {
        // Mount and showDashboard each load once. An empty result or error
        // does not request another visit or restart a signed-out redirect.
        if (!userData?.isLoggedIn) return;
        if (currentView === 'users' && !usersLoaded) {
            fetchUsers();
        } else if (currentView === 'settings' && !signupSettings) {
            fetchSettings();
        }
    });
    // The row variable shadows the user store inside the users table.
    const ownEmail = $derived($user.email);

    /**
     * Act as a creator to give support (#523). The server decides who may act as whom.
     * @param {any} target
     */
    async function actAs(target) {
        const t = takeoverText($takeoverLocale);
        if (!window.confirm(fill(t.confirm, { name: target.name || target.email }))) return;
        try {
            await beginTakeover(target.id);
        } catch (err) {
            window.alert(fill(t.failed, { reason: err instanceof Error ? err.message : String(err) }));
        }
    }
</script>

<svelte:head>
    <title>{$_('organizationAdmin.overview.title')} - LAMB</title>
</svelte:head>

<div class="min-h-screen bg-gray-50">
    <!-- Navigation Header -->
    <nav aria-label={$_('organizationAdmin.overview.title')} class="bg-white shadow-sm border-b border-gray-200">
        <div class="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
            <div class="flex min-h-16">
                <div class="flex min-w-0 flex-wrap items-stretch gap-x-6">
                    <div class="flex min-w-0 items-center py-2">
                        <h1 class="text-xl font-semibold text-gray-800">{$_('organizationAdmin.overview.title')}</h1>
                    </div>
                    <div class="flex flex-wrap gap-x-4 sm:gap-x-8">
                        <button
                            class="inline-flex min-h-11 items-center px-1 pt-1 border-b-2 text-sm font-medium transition-colors duration-200 {currentView === 'dashboard' ? 'border-[#2271b3] text-[#2271b3]' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                            onclick={showDashboard}
                        >
                            {$_('admin.tabs.dashboard')}
                        </button>
                        <button
                            class="inline-flex min-h-11 items-center px-1 pt-1 border-b-2 text-sm font-medium transition-colors duration-200 {currentView === 'users' ? 'border-[#2271b3] text-[#2271b3]' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                            onclick={showUsers}
                        >
                            {$_('admin.tabs.users')}
                        </button>
                        <button
                            class="inline-flex min-h-11 items-center px-1 pt-1 border-b-2 text-sm font-medium transition-colors duration-200 {currentView === 'assistants' ? 'border-[#2271b3] text-[#2271b3]' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                            onclick={showAssistants}
                        >
                            {$usageText('assistantUsage.title')}
                        </button>
                        <button
                            class="inline-flex min-h-11 items-center px-1 pt-1 border-b-2 text-sm font-medium transition-colors duration-200 {currentView === 'lti-activities' ? 'border-[#2271b3] text-[#2271b3]' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                            onclick={showLtiActivities}
                        >
                            {$_('organizationAdmin.overview.activities')}
                        </button>
                        <button
                            class="inline-flex min-h-11 items-center px-1 pt-1 border-b-2 text-sm font-medium transition-colors duration-200 {currentView === 'settings' ? 'border-[#2271b3] text-[#2271b3]' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                            onclick={showSettings}
                        >
                            {$_('nav.settings')}
                        </button>
                    </div>
                </div>
            </div>
        </div>
    </nav>

    <!-- Main Content -->
    <main class="max-w-7xl mx-auto py-6 sm:px-6 lg:px-8">
        <div class="px-4 py-6 sm:px-0">
            
            <!-- Error Display -->
            {#if error}
                <div class="mb-6 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                    <span class="block sm:inline">{error}</span>
                </div>
            {/if}

            <!-- Dashboard View -->
            {#if currentView === 'dashboard'}
                <div class="mb-6">
                    <!-- Organization Header -->
                    {#if dashboardData}
                        {#key targetOrgSlug}
                            <ServiceLog orgSlug={targetOrgSlug} />
                        {/key}
                        <div class="bg-gradient-to-r from-brand to-brand-hover rounded-lg shadow-lg mb-6">
                            <div class="px-6 py-6 text-white">
                                <div class="flex items-center justify-between">
                                    <div>
                                        <h1 class="text-3xl font-bold mb-2">
                                            {dashboardData.organization.name}
                                        </h1>
                                        <p class="text-blue-100 text-lg">{$_('organizationAdmin.overview.administration')}</p>
                                    </div>
                                    <div class="text-right">
                                        {#if targetOrgSlug}
                                            <div class="text-blue-200 text-xs mb-1">
                                                <svg class="inline h-3 w-3 mr-1" fill="currentColor" viewBox="0 0 20 20">
                                                    <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clip-rule="evenodd"></path>
                                                </svg>
                                                {$_('organizationAdmin.overview.system')}
                                            </div>
                                        {/if}
                                        <div class="text-blue-100 text-sm mb-1">{$_('organizationAdmin.overview.organizationId')}</div>
                                        <div class="font-mono text-white">{dashboardData.organization.slug}</div>
                                    </div>
                                </div>
                                
                                <!-- Signup Key Display -->
                                {#if dashboardData.settings.signup_key_set}
                                    <div class="mt-4 bg-blue-800 bg-opacity-50 rounded-md p-4">
                                        <div class="flex items-center justify-between">
                                            <div>
                                                <h4 class="text-sm font-medium text-blue-100 mb-1">{$_('organizationAdmin.overview.signup')}</h4>
                                                <div class="font-mono text-white text-lg" id="signup-key-display">
                                                    {showSignupKey ? signupKey : '••••••••••••••••'}
                                                </div>
                                            </div>
                                            <button
                                                type="button"
                                                class="ml-4 px-3 py-1 bg-brand hover:bg-brand-hover text-white text-sm rounded-md transition-colors"
                                                onclick={toggleSignupKeyVisibility}
                                            >
                                                {showSignupKey ? $_('organizationAdmin.overview.hide') : $_('organizationAdmin.overview.show')}
                                            </button>
                                        </div>
                                        <p class="text-blue-200 text-xs mt-2">
                                            {$_('organizationAdmin.overview.share')}
                                        </p>
                                    </div>
                                {:else}
                                    <div class="mt-4 bg-white bg-opacity-90 rounded-md p-3">
                                        <p class="text-blue-900 text-sm">
                                            <svg class="inline h-4 w-4 mr-1 text-blue-800 opacity-75" fill="currentColor" viewBox="0 0 20 20">
                                                <path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clip-rule="evenodd"></path>
                                            </svg>
                                            {$_('organizationAdmin.overview.noSignup')}
                                        </p>
                                    </div>
                                {/if}
                                <div class="mt-3 bg-white bg-opacity-90 rounded-md p-3">
                                    {#if dashboardData.settings.lti_creator_enabled}
                                        <p class="text-blue-900 text-sm">
                                            <svg class="inline h-4 w-4 mr-1 text-green-600" fill="currentColor" viewBox="0 0 20 20">
                                                <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clip-rule="evenodd"></path>
                                            </svg>
                                            {$_('organizationAdmin.overview.ltiEnabled')}
                                        </p>
                                    {:else}
                                        <p class="text-blue-900 text-sm">
                                            <svg class="inline h-4 w-4 mr-1 text-blue-800 opacity-75" fill="currentColor" viewBox="0 0 20 20">
                                                <path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clip-rule="evenodd"></path>
                                            </svg>
                                            {$_('organizationAdmin.overview.noLti')}
                                        </p>
                                    {/if}
                                </div>
                            </div>
                        </div>
                    {/if}
                    
                    {#if isLoadingDashboard}
                        <div class="text-center py-12">
                            <div class="inline-block animate-spin rounded-full h-8 w-8 border-b-2 border-brand"></div>
                            <p class="mt-2 text-gray-600">{$_('organizationAdmin.overview.loading')}</p>
                        </div>
                    {:else if dashboardData}
                        <!-- Organization Stats -->
                        <div class="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4 mb-6">
                            <!-- Users Card (clickable) -->
                            <button
                                class="bg-white overflow-hidden shadow rounded-lg text-left hover:shadow-md hover:ring-2 hover:ring-brand/30 transition-all cursor-pointer"
                                onclick={() => showUsers()}
                            >
                                <div class="p-5">
                                    <div class="flex items-center">
                                        <div class="flex-shrink-0 bg-blue-100 rounded-lg p-3">
                                            <svg class="h-6 w-6 text-blue-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4.354a4 4 0 110 5.292M15 21H3v-1a6 6 0 0112 0v1zm0 0h6v-1a6 6 0 00-9-5.197m13.5-9a2.25 2.25 0 11-4.5 0 2.25 2.25 0 014.5 0z" />
                                            </svg>
                                        </div>
                                        <div class="ml-4 flex-1">
                                            <dt class="text-sm font-medium text-gray-500">{$_('admin.tabs.users')}</dt>
                                            <dd class="text-2xl font-semibold text-gray-900">{dashboardData.stats.total_users}</dd>
                                        </div>
                                    </div>
                                    <div class="mt-3 flex items-center gap-4 text-sm">
                                        <span class="text-green-600 font-medium">{$_('organizationAdmin.overview.active', { values: { count: dashboardData.stats.active_users } })}</span>
                                        {#if dashboardData.stats.disabled_users > 0}
                                            <span class="text-gray-400">{$_('organizationAdmin.overview.disabled', { values: { count: dashboardData.stats.disabled_users } })}</span>
                                        {/if}
                                    </div>
                                    <div class="mt-2 text-xs text-brand font-medium">{$_('organizationAdmin.overview.viewUsers')}</div>
                                </div>
                            </button>

                            <!-- Assistants Card (clickable) -->
                            <button
                                class="bg-white overflow-hidden shadow rounded-lg text-left hover:shadow-md hover:ring-2 hover:ring-brand/30 transition-all cursor-pointer"
                                onclick={() => showAssistants()}
                            >
                                <div class="p-5">
                                    <div class="flex items-center">
                                        <div class="flex-shrink-0 bg-purple-100 rounded-lg p-3">
                                            <svg class="h-6 w-6 text-purple-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.75 3.104v5.714a2.25 2.25 0 01-.659 1.591L5 14.5M9.75 3.104c-.251.023-.501.05-.75.082m.75-.082a24.301 24.301 0 014.5 0m0 0v5.714c0 .597.237 1.17.659 1.591L19.8 15.3M14.25 3.104c.251.023.501.05.75.082M19.8 15.3l-1.57.393A9.065 9.065 0 0112 15a9.065 9.065 0 00-6.23.693L5 14.5m14.8.8l1.402 1.402c1.232 1.232.65 3.318-1.067 3.611A48.309 48.309 0 0112 21c-2.773 0-5.491-.235-8.135-.687-1.718-.293-2.3-2.379-1.067-3.61L5 14.5" />
                                            </svg>
                                        </div>
                                        <div class="ml-4 flex-1">
                                            <dt class="text-sm font-medium text-gray-500">{$_('nav.assistants')}</dt>
                                            <dd class="text-2xl font-semibold text-gray-900">{dashboardData.stats.total_assistants ?? 0}</dd>
                                        </div>
                                    </div>
                                    <div class="mt-3 flex items-center gap-4 text-sm">
                                        <span class="text-green-600 font-medium">{$_('organizationAdmin.overview.published', { values: { count: dashboardData.stats.published_assistants ?? 0 } })}</span>
                                        {#if (dashboardData.stats.total_assistants ?? 0) - (dashboardData.stats.published_assistants ?? 0) > 0}
                                            <span class="text-gray-400">{$_('organizationAdmin.overview.drafts', { values: { count: (dashboardData.stats.total_assistants ?? 0) - (dashboardData.stats.published_assistants ?? 0) } })}</span>
                                        {/if}
                                    </div>
                                    <div class="mt-2 text-xs text-brand font-medium">{$_('organizationAdmin.overview.viewAssistants')}</div>
                                </div>
                            </button>

                            <!-- LTI Activities Card (clickable) -->
                            <button
                                class="bg-white overflow-hidden shadow rounded-lg text-left hover:shadow-md hover:ring-2 hover:ring-brand/30 transition-all cursor-pointer"
                                onclick={() => showLtiActivities()}
                            >
                                <div class="p-5">
                                    <div class="flex items-center">
                                        <div class="flex-shrink-0 bg-orange-100 rounded-lg p-3">
                                            <svg class="h-6 w-6 text-orange-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M13.19 8.688a4.5 4.5 0 011.242 7.244l-4.5 4.5a4.5 4.5 0 01-6.364-6.364l1.757-1.757m9.86-2.54a4.5 4.5 0 00-6.364-6.364L4.5 8.257m10.5.743l4.5-4.5" />
                                            </svg>
                                        </div>
                                        <div class="ml-4 flex-1">
                                            <dt class="text-sm font-medium text-gray-500">{$_('organizationAdmin.overview.activities')}</dt>
                                            <dd class="text-2xl font-semibold text-gray-900">{dashboardData.stats.total_lti_activities ?? 0}</dd>
                                        </div>
                                    </div>
                                    <div class="mt-3 text-sm text-gray-500">
                                        {$_('organizationAdmin.overview.integrations')}
                                    </div>
                                    <div class="mt-2 text-xs text-brand font-medium">{$_('organizationAdmin.overview.viewActivities')}</div>
                                </div>
                            </button>

                            <!-- API Status Card -->
                            <div class="bg-white overflow-hidden shadow rounded-lg">
                                <div class="p-5">
                                    <div class="flex items-center">
                                        <div class="flex-shrink-0 bg-green-100 rounded-lg p-3">
                                            <svg class="h-6 w-6 text-green-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M5.25 14.25h13.5m-13.5 0a3 3 0 01-3-3m3 3a3 3 0 100 6h13.5a3 3 0 100-6m-16.5-3a3 3 0 013-3h13.5a3 3 0 013 3m-19.5 0a4.5 4.5 0 01.9-2.7L5.737 5.1a3.375 3.375 0 012.7-1.35h7.126c1.062 0 2.062.5 2.7 1.35l2.587 3.45a4.5 4.5 0 01.9 2.7m0 0a3 3 0 01-3 3m0 3h.008v.008h-.008v-.008zm0-6h.008v.008h-.008v-.008zm-3 6h.008v.008h-.008v-.008zm0-6h.008v.008h-.008v-.008z" />
                                            </svg>
                                        </div>
                                        <div class="ml-4 flex-1">
                                            <dt class="text-sm font-medium text-gray-500">{$_('organizationAdmin.overview.apiStatus')}</dt>
                                            <dd class="text-lg font-semibold">
                                                {#if dashboardData.api_status}
                                                    {#if dashboardData.api_status.overall_status === 'working'}
                                                        <span class="text-green-600">{$_('organizationAdmin.overview.working')}</span>
                                                    {:else if dashboardData.api_status.overall_status === 'partial'}
                                                        <span class="text-yellow-600">{$_('organizationAdmin.overview.partial')}</span>
                                                    {:else if dashboardData.api_status.overall_status === 'error'}
                                                        <span class="text-red-600">{$_('common.error')}</span>
                                                    {:else}
                                                        <span class="text-gray-500">{$_('organizationAdmin.overview.notSet')}</span>
                                                    {/if}
                                                {:else}
                                                    <span class="text-gray-500">{$_('common.unknown')}</span>
                                                {/if}
                                            </dd>
                                        </div>
                                    </div>
                                    {#if dashboardData.api_status}
                                        <div class="mt-3 text-sm text-gray-500">
                                            {$_('organizationAdmin.overview.available', { values: { count: dashboardData.api_status.summary.total_models } })}
                                        </div>
                                    {/if}
                                </div>
                            </div>
                        </div>

                        <!-- Default Models -->
                        {#if dashboardData.default_models}
                            <div class="bg-white overflow-hidden shadow rounded-lg mb-6">
                                <div class="px-4 py-5 sm:p-6">
                                    <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.overview.defaultModels')}</h3>
                                    <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                                        <div class="border border-gray-200 rounded-lg p-4">
                                            <div class="text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">{$_('admin.modelDefaults.global')}</div>
                                            {#if dashboardData.default_models.global_default?.model}
                                                <div class="text-sm font-semibold text-gray-900">{dashboardData.default_models.global_default.model}</div>
                                                <div class="text-xs text-gray-500 mt-0.5">{$_('organizationAdmin.overview.provider')} <span class="capitalize">{dashboardData.default_models.global_default.provider}</span></div>
                                            {:else}
                                                <div class="text-sm text-gray-400 italic">{$_('organizationAdmin.overview.unset')}</div>
                                            {/if}
                                        </div>
                                        <div class="border border-gray-200 rounded-lg p-4">
                                            <div class="text-xs font-medium text-gray-500 uppercase tracking-wide mb-1">{$_('organizationAdmin.overview.fast')}</div>
                                            {#if dashboardData.default_models.small_fast?.model}
                                                <div class="text-sm font-semibold text-gray-900">{dashboardData.default_models.small_fast.model}</div>
                                                <div class="text-xs text-gray-500 mt-0.5">{$_('organizationAdmin.overview.provider')} <span class="capitalize">{dashboardData.default_models.small_fast.provider}</span></div>
                                            {:else}
                                                <div class="text-sm text-gray-400 italic">{$_('organizationAdmin.overview.unset')}</div>
                                            {/if}
                                        </div>
                                    </div>
                                </div>
                            </div>
                        {/if}

                        <!-- Enabled Models per Connector -->
                        {#if dashboardData.api_status && Object.keys(dashboardData.api_status.providers).length > 0}
                            <div class="bg-white overflow-hidden shadow rounded-lg mb-6">
                                <div class="px-4 py-5 sm:p-6">
                                    <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.overview.connectors')}</h3>
                                    <div class="space-y-3">
                                        {#each Object.entries(dashboardData.api_status.providers) as [providerName, providerStatus]}
                                            <div class="bg-gray-50 rounded-lg p-4">
                                                <div class="flex items-center justify-between mb-2">
                                                    <h5 class="font-medium text-gray-900 capitalize">{providerName}</h5>
                                                    <span class="px-2 py-1 text-xs rounded-full {
                                                        providerStatus.status === 'working' ? 'bg-green-100 text-green-800' :
                                                        'bg-gray-100 text-gray-800'
                                                    }">
                                                        {providerLabel(providerStatus.status)}
                                                    </span>
                                                </div>
                                                {#if providerStatus.enabled_models && providerStatus.enabled_models.length > 0}
                                                    <div class="mb-1">
                                                        <div class="text-xs text-gray-600 mb-1">
                                                            {$_('organizationAdmin.overview.enabled', { values: { count: providerStatus.enabled_models.length } })}
                                                            {#if providerStatus.default_model}
                                                                <span class="text-brand">• {$_('organizationAdmin.overview.defaultModel', { values: { model: providerStatus.default_model } })}</span>
                                                            {/if}
                                                        </div>
                                                        <div class="flex flex-wrap gap-1">
                                                            {#each providerStatus.enabled_models.slice(0, 8) as model}
                                                                <span class="inline-block px-2 py-1 text-xs bg-brand/10 text-brand rounded {
                                                                    model === providerStatus.default_model ? 'ring-2 ring-brand' : ''
                                                                }">
                                                                    {model}
                                                                </span>
                                                            {/each}
                                                            {#if providerStatus.enabled_models.length > 8}
                                                                <span class="inline-block px-2 py-1 text-xs bg-gray-100 text-gray-600 rounded">
                                                                    {$_('organizationAdmin.overview.more', { values: { count: providerStatus.enabled_models.length - 8 } })}
                                                                </span>
                                                            {/if}
                                                        </div>
                                                    </div>
                                                {:else}
                                                    <div class="text-xs text-gray-500 italic">{$_('organizationAdmin.overview.none')}</div>
                                                {/if}
                                            </div>
                                        {/each}
                                    </div>
                                </div>
                            </div>
                        {/if}

                        <!-- Quick Settings -->
                        <div class="bg-white overflow-hidden shadow rounded-lg">
                            <div class="px-4 py-5 sm:p-6">
                                <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.overview.quick')}</h3>
                                <div class="space-y-3">
                                    <div class="flex items-center justify-between">
                                        <span class="text-sm text-gray-600">{$_('organizationAdmin.overview.signupEnabled')}</span>
                                        <span class="text-sm font-medium {dashboardData.settings.signup_enabled ? 'text-green-600' : 'text-gray-400'}">
                                            {dashboardData.settings.signup_enabled ? $_('organizationAdmin.overview.yes') : $_('organizationAdmin.overview.no')}
                                        </span>
                                    </div>
                                    <div class="flex items-center justify-between">
                                        <span class="text-sm text-gray-600">{$_('organizationAdmin.overview.hasKey')}</span>
                                        <span class="text-sm font-medium {dashboardData.settings.signup_key_set ? 'text-green-600' : 'text-gray-400'}">
                                            {dashboardData.settings.signup_key_set ? $_('organizationAdmin.overview.yes') : $_('organizationAdmin.overview.no')}
                                        </span>
                                    </div>
                                    <div class="flex items-center justify-between">
                                        <span class="text-sm text-gray-600">{$_('organizationAdmin.overview.apiConfigured')}</span>
                                        <span class="text-sm font-medium {dashboardData.settings.api_configured ? 'text-green-600' : 'text-gray-400'}">
                                            {dashboardData.settings.api_configured ? $_('organizationAdmin.overview.yes') : $_('organizationAdmin.overview.no')}
                                        </span>
                                    </div>
                                </div>
                            </div>
                        </div>
                    {/if}
                </div>
            {/if}

            <!-- Users View -->
            {#if currentView === 'users'}
                <div class="mb-6">
                    <!-- Organization Header for Users -->
                    {#if dashboardData}
                        <div class="bg-white border-l-4 border-brand shadow-sm rounded-lg mb-4">
                            <div class="px-4 py-3">
                                <div class="flex items-center justify-between">
                                    <div>
                                        <h1 class="text-xl font-semibold text-gray-900">{dashboardData.organization.name}</h1>
                                        <p class="text-sm text-gray-600">{$_('admin.users.title')}</p>
                                    </div>
                                    <div class="text-right text-sm text-gray-500">
                                        {#if targetOrgSlug}
                                            <div class="text-xs text-brand mb-1">
                                                <svg class="inline h-3 w-3 mr-1" fill="currentColor" viewBox="0 0 20 20">
                                                    <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clip-rule="evenodd"></path>
                                                </svg>
                                                {$_('organizationAdmin.overview.system')}
                                            </div>
                                        {/if}
                                        {$_('organizationAdmin.people.total', { values: { count: usersTotalItems } })}
                                    </div>
                                </div>
                            </div>
                        </div>
                    {/if}
                    
                    <!-- Header with Create Button -->
                    <div class="flex justify-between items-center mb-4">
                        <h2 class="text-2xl font-semibold text-gray-800">{$_('organizationAdmin.people.manage')}</h2>
                        <button
                            class="bg-brand hover:bg-brand-hover text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline"
                            onclick={openCreateUserModal}
                        >
                            {$_('admin.users.actions.create')}
                        </button>
                    </div>

                    {#if usersError}
                        <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                            <span class="block sm:inline">{usersError}</span>
                        </div>
                    {/if}

                    <!-- Filters and Search Controls -->
                    <div class="bg-white shadow-sm rounded-lg p-4 mb-4">
                        <div class="grid grid-cols-1 md:grid-cols-4 gap-4">
                            <!-- Search -->
                            <div class="md:col-span-2">
                                <label for="users-search" class="block text-sm font-medium text-gray-700 mb-1">{$_('organizationAdmin.people.search')}</label>
                                <input
                                    id="users-search"
                                    type="text"
                                    placeholder={$_('organizationAdmin.people.placeholder')}
                                    bind:value={usersSearchQuery}
                                    oninput={handleUsersSearchChange}
                                    class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-brand focus:border-transparent"
                                />
                            </div>
                            
                            <!-- User Type Filter -->
                            <div>
                                <label for="filter-user-type" class="block text-sm font-medium text-gray-700 mb-1">{$_('admin.users.filters.type')}</label>
                                <select
                                    id="filter-user-type"
                                    bind:value={usersFilterUserType}
                                    onchange={handleUsersFilterChange}
                                    class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-brand"
                                >
                                    <option value="all">{$_('organizationAdmin.people.allTypes')}</option>
                                    <option value="creator">{$_('admin.users.filtersOptions.creator')}</option>
                                    <option value="lti_creator">{$_('admin.users.filtersOptions.ltiCreator')}</option>
                                    <option value="end_user">{$_('admin.users.filtersOptions.endUser')}</option>
                                </select>
                            </div>
                            
                            <!-- Status Filter -->
                            <div>
                                <label for="filter-status" class="block text-sm font-medium text-gray-700 mb-1">{$_('admin.users.filters.status')}</label>
                                <select
                                    id="filter-status"
                                    bind:value={usersFilterStatus}
                                    onchange={handleUsersFilterChange}
                                    class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-brand"
                                >
                                    <option value="all">{$_('organizationAdmin.people.allStatuses')}</option>
                                    <option value="enabled">{$_('organizationAdmin.people.enabled')}</option>
                                    <option value="disabled">{$_('organizationAdmin.people.disabled')}</option>
                                </select>
                            </div>
                        </div>
                    </div>

                    {#if isLoadingUsers}
                        <div class="text-center py-12">
                            <div class="inline-block animate-spin rounded-full h-8 w-8 border-b-2 border-brand"></div>
                            <p class="mt-2 text-gray-600">{$_('admin.users.loading')}</p>
                        </div>
                    {:else}
                        <!-- Bulk Actions Toolbar -->
                        {#if selectedUsers.length > 0}
                            <div class="bg-blue-50 border-l-4 border-blue-500 p-4 mb-4 rounded-r-lg shadow-sm">
                                <div class="flex items-center justify-between flex-wrap gap-3">
                                    <div class="flex items-center">
                                        <svg class="h-5 w-5 text-blue-600 mr-2" fill="currentColor" viewBox="0 0 20 20">
                                            <path fill-rule="evenodd" d="M18 10a8 8 0 11-16 0 8 8 0 0116 0zm-7-4a1 1 0 11-2 0 1 1 0 012 0zM9 9a1 1 0 000 2v3a1 1 0 001 1h1a1 1 0 100-2v-3a1 1 0 00-1-1H9z" clip-rule="evenodd" />
                                        </svg>
                                        <span class="text-sm font-medium text-blue-900">
                                            {$_('organizationAdmin.people.selected', { values: { count: selectedUsers.length } })}
                                        </span>
                                    </div>
                                    <div class="flex gap-2">
                                        <button
                                            onclick={openBulkDisableModal}
                                            class="inline-flex items-center px-3 py-1.5 border border-transparent text-sm font-medium rounded-md text-white bg-yellow-600 hover:bg-yellow-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-yellow-500"
                                        >
                                            <svg class="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728L5.636 5.636m12.728 12.728L18.364 5.636M5.636 18.364l12.728-12.728" />
                                            </svg>
                                            {$_('organizationAdmin.people.disableSelected')}
                                        </button>
                                        <button
                                            onclick={openBulkEnableModal}
                                            class="inline-flex items-center px-3 py-1.5 border border-transparent text-sm font-medium rounded-md text-white bg-green-600 hover:bg-green-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-green-500"
                                        >
                                            <svg class="w-4 h-4 mr-1.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                                            </svg>
                                            {$_('organizationAdmin.people.enableSelected')}
                                        </button>
                                        <button
                                            onclick={() => { displayUsers.forEach(u => u.selected = false); selectedUsers = []; }}
                                            class="inline-flex items-center px-3 py-1.5 border border-gray-300 text-sm font-medium rounded-md text-gray-700 bg-white hover:bg-gray-50 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand"
                                        >
                                            {$_('common.clearSelection')}
                                        </button>
                                    </div>
                                </div>
                            </div>
                        {/if}

                        <!-- Users Table -->
                        <div class="overflow-x-auto shadow-md sm:rounded-lg mb-6 border border-gray-200">
                            <table class="min-w-full divide-y divide-gray-200">
                                <thead class="bg-gray-50">
                                    <tr>
                                        <!-- Select All Checkbox -->
                                        <th scope="col" class="px-3 py-3 text-left">
                                            <input
                                                type="checkbox"
                                                aria-label={$_('organizationAdmin.people.all')}
                                                checked={selectedUsers.length > 0 && selectedUsers.length === displayUsers.filter(u => !(userData && userData.email === u.email)).length}
                                                onchange={(e) => {
                                                    const checked = e.target?.checked;
                                                    displayUsers = displayUsers.map(u => {
                                                        // Don't allow selection of current user
                                                        if (userData && userData.email === u.email) {
                                                            return u;
                                                        }
                                                        return {...u, selected: checked};
                                                    });
                                                }}
                                                class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded"
                                            />
                                        </th>
                                        <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                            <div class="flex flex-col">
                                                <span>{$_('admin.users.table.name')}</span>
                                                <span class="text-gray-400">{$_('admin.users.table.email')}</span>
                                            </div>
                                        </th>
                                        <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                            <div class="flex flex-col">
                                                <span>{$_('admin.users.filters.type')}</span>
                                                <span class="text-gray-400">{$_('admin.users.filters.status')}</span>
                                            </div>
                                        </th>
                                        <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                            {$_('admin.users.table.actions')}
                                        </th>
                                        <th scope="col" class="px-6 py-3 text-center text-xs font-medium text-brand uppercase tracking-wider">
                                            {$_('organizationAdmin.people.canShare')}
                                        </th>
                                    </tr>
                                </thead>
                                <tbody class="bg-white divide-y divide-gray-200">
                                    {#if displayUsers.length === 0}
                                        <tr>
                                            <td colspan="5" class="px-6 py-8 text-center text-gray-500">
                                                {#if usersSearchQuery || usersFilterUserType !== 'all' || usersFilterStatus !== 'all'}
                                                    {$_('organizationAdmin.people.noMatch')}
                                                {:else}
                                                    {$_('organizationAdmin.people.empty')}
                                                {/if}
                                            </td>
                                        </tr>
                                    {:else}
                                        {#each displayUsers as user (user.id)}
                                            <tr class="hover:bg-gray-50 {user.selected ? 'bg-blue-50' : ''}">
                                                <!-- Checkbox -->
                                                <td class="px-3 py-4 whitespace-nowrap">
                                                    <input
                                                        type="checkbox"
                                                        aria-label={$_('organizationAdmin.people.select', { values: { name: user.name || user.email } })}
                                                        bind:checked={user.selected}
                                                        disabled={userData && userData.email === user.email}
                                                        class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded disabled:opacity-50 disabled:cursor-not-allowed"
                                                    />
                                                </td>
                                                <!-- Name / Email -->
                                                <td class="px-6 py-4 whitespace-nowrap">
                                                    <div class="text-sm font-medium text-gray-900">{user.name || '-'}</div>
                                                    <div class="text-xs text-gray-500">
                                                        {user.email}
                                                        {#if userData && userData.email === user.email}
                                                            <span class="italic">{$_('organizationAdmin.people.you')}</span>
                                                        {/if}
                                                    </div>
                                                </td>
                                                <!-- User Type / Status -->
                                                <td class="px-6 py-4 whitespace-nowrap" style="font-size: 0.8125rem;">
                                                    <div>
                                                        {#if user.auth_provider === 'lti_creator'}
                                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-blue-100 text-blue-800">
                                                                {$_('admin.users.filtersOptions.ltiCreator')}
                                                            </span>
                                                        {:else if user.user_type === 'end_user'}
                                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-purple-100 text-purple-800">
                                                                {$_('admin.users.filtersOptions.endUser')}
                                                            </span>
                                                        {:else}
                                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-brand/10 text-brand">
                                                                {$_('admin.users.filtersOptions.creator')}
                                                            </span>
                                                        {/if}
                                                    </div>
                                                    <div class="mt-1">
                                                        <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full {user.enabled ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'}">
                                                            {user.enabled ? $_('organizationAdmin.people.enabled') : $_('organizationAdmin.people.disabled')}
                                                        </span>
                                                    </div>
                                                    <CreatorImageAccess {user} orgSlug={targetOrgSlug} saved={fetchUsers} />
                                                </td>
                                                <!-- Actions -->
                                                <td class="px-6 py-4 whitespace-nowrap text-xs font-medium">
                                                    <div class="flex flex-col gap-1">
                                                        <!-- Change Password (only for non-LTI users) -->
                                                        {#if user.auth_provider !== 'lti_creator'}
                                                            <button
                                                                class="inline-flex items-center gap-1 text-amber-600 hover:text-amber-800"
                                                                title={$_('admin.users.actions.changePassword')}
                                                                aria-label={$_('organizationAdmin.people.passwordFor', { values: { name: user.name || user.email } })}
                                                                onclick={() => openChangePasswordModal(user)}
                                                            >
                                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z" />
                                                                </svg>
                                                                {$_('organizationAdmin.people.password')}
                                                            </button>
                                                        {/if}

                                                        <!-- Act as this creator (#523) -->
                                                        {#if user.email !== ownEmail}
                                                            <button
                                                                class="inline-flex items-center gap-1 text-orange-700 hover:text-orange-900"
                                                                title={takeoverText($takeoverLocale).actAsTitle}
                                                                aria-label={`${takeoverText($takeoverLocale).actAs} ${user.name || user.email}`}
                                                                onclick={() => actAs(user)}
                                                            >
                                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4" aria-hidden="true">
                                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M15.75 9V5.25A2.25 2.25 0 0013.5 3h-6a2.25 2.25 0 00-2.25 2.25v13.5A2.25 2.25 0 007.5 21h6a2.25 2.25 0 002.25-2.25V15m3 0l3-3m0 0l-3-3m3 3H9" />
                                                                </svg>
                                                                {takeoverText($takeoverLocale).actAs}
                                                            </button>
                                                        {/if}
                                                        <!-- Enable/Disable Toggle -->
                                                        {#if !(userData && userData.email === user.email)}
                                                            {#if user.enabled}
                                                                <button
                                                                    class="inline-flex items-center gap-1 text-yellow-600 hover:text-yellow-800"
                                                                    title={$_('admin.users.actions.disable')}
                                                                    aria-label={$_('organizationAdmin.people.disableUser', { values: { name: user.name || user.email } })}
                                                                    onclick={() => toggleUserStatus(user)}
                                                                >
                                                                    <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                                        <path stroke-linecap="round" stroke-linejoin="round" d="M18.364 18.364A9 9 0 005.636 5.636m12.728 12.728A9 9 0 015.636 5.636" />
                                                                    </svg>
                                                                    {$_('organizationAdmin.people.disable')}
                                                                </button>
                                                            {:else}
                                                                <button
                                                                    class="inline-flex items-center gap-1 text-green-600 hover:text-green-800"
                                                                    title={$_('admin.users.actions.enable')}
                                                                    aria-label={$_('organizationAdmin.people.enableUser', { values: { name: user.name || user.email } })}
                                                                    onclick={() => toggleUserStatus(user)}
                                                                >
                                                                    <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                                        <path stroke-linecap="round" stroke-linejoin="round" d="M9 12.75L11.25 15 15 9.75M21 12a9 9 0 11-18 0 9 9 0 0118 0z" />
                                                                    </svg>
                                                                    {$_('organizationAdmin.people.enable')}
                                                                </button>
                                                            {/if}
                                                        {/if}
                                                    </div>
                                                </td>
                                                <!-- Can Share Permission -->
                                                <td class="px-6 py-4 whitespace-nowrap text-center">
                                                    <label class="relative inline-flex items-center cursor-pointer">
                                                        <input 
                                                            type="checkbox" 
                                                            class="sr-only peer"
                                                            aria-label={$_('organizationAdmin.people.shareFor', { values: { name: user.name || user.email } })}
                                                            checked={getUserCanShare(user)}
                                                            onchange={(e) => toggleUserSharingPermission(user, e.target?.checked)}
                                                        />
                                                        <div class="w-11 h-6 bg-gray-200 peer-focus:outline-none peer-focus:ring-4 peer-focus:ring-blue-300 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-5 after:w-5 after:transition-all peer-checked:bg-blue-600"></div>
                                                    </label>
                                                </td>
                                            </tr>
                                        {/each}
                                    {/if}
                                </tbody>
                            </table>
                        </div>
                        
                        <!-- Pagination -->
                        {#if usersTotalPages > 1}
                            <Pagination
                                currentPage={usersPage}
                                totalPages={usersTotalPages}
                                on:pageChange={handleUsersPageChange}
                                itemsPerPage={usersPerPage}
                                itemsPerPageOptions={[10, 25, 50, 100]}
                                on:itemsPerPageChange={handleUsersPerPageChange}
                            />
                        {/if}
                    {/if}
                </div>
            {/if}

            {#if currentView === 'assistants'}
                <AssistantOverview
                    token={$user.token}
                    orgSlug={targetOrgSlug}
                    organization={dashboardData?.organization?.name}
                    system={$user.data?.role === 'admin'}
                    share={openAssistantSharingModal}
                    revision={assistantRefresh}
                />
            {/if}

            <!-- LTI Activities View -->
            {#if currentView === 'lti-activities'}
                <div class="mb-6">
                    <!-- Organization Header for LTI Activities -->
                    {#if dashboardData}
                        <div class="bg-white border-l-4 border-brand shadow-sm rounded-lg mb-4">
                            <div class="px-4 py-3">
                                <div class="flex items-center justify-between">
                                    <div>
                                        <h1 class="text-xl font-semibold text-gray-900">{dashboardData.organization.name}</h1>
                                        <p class="text-sm text-gray-600">{$_('organizationAdmin.overview.activities')}</p>
                                    </div>
                                    <div class="text-right text-sm text-gray-500">
                                        {#if targetOrgSlug}
                                            <span class="text-xs text-brand">{$_('organizationAdmin.overview.system')}</span>
                                        {/if}
                                        <div>{$_('organizationAdmin.status.id', { values: { slug: dashboardData.organization.slug } })}</div>
                                    </div>
                                </div>
                            </div>
                        </div>
                    {/if}

                    <div class="bg-white overflow-hidden shadow rounded-lg">
                        <div class="px-4 py-5 sm:p-6">
                            <div class="flex items-center justify-between mb-2">
                                <h3 class="text-lg leading-6 font-medium text-gray-900">{$_('organizationAdmin.overview.activities')}</h3>
                                <button
                                    class="bg-gray-200 hover:bg-gray-300 text-gray-800 font-medium py-1.5 px-3 rounded text-sm focus:outline-none focus:shadow-outline"
                                    onclick={fetchLtiActivities}
                                >
                                    {$_('common.refresh')}
                                </button>
                            </div>
                            <p class="text-sm text-gray-600 mb-4">
                                {$_('organizationAdmin.activities.intro')}
                            </p>

                            {#if isLoadingLtiActivities}
                                <div class="flex items-center justify-center py-8">
                                    <div class="inline-block animate-spin rounded-full h-6 w-6 border-b-2 border-brand mr-3"></div>
                                    <span class="text-gray-500">{$_('organizationAdmin.activities.loading')}</span>
                                </div>
                            {:else}
                                {#if ltiActivitiesError}
                                    <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                                        <strong class="font-bold">{$_('admin.users.errorTitle')} </strong>
                                        <span class="block sm:inline">{ltiActivitiesError}</span>
                                    </div>
                                {/if}
                                {#if ltiActivitiesSuccess}
                                    <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded relative" role="alert">
                                        <span>{ltiActivitiesSuccess}</span>
                                    </div>
                                {/if}

                                {#if ltiActivities.length === 0}
                                    <div class="text-center py-8">
                                        <svg class="mx-auto h-12 w-12 text-gray-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 012-2m0 0V5a2 2 0 012-2h6a2 2 0 012 2v2M7 7h10" />
                                        </svg>
                                        <h3 class="mt-2 text-sm font-medium text-gray-900">{$_('organizationAdmin.activities.empty')}</h3>
                                        <p class="mt-1 text-sm text-gray-500">
                                            {$_('organizationAdmin.activities.creation')}
                                        </p>
                                    </div>
                                {:else}
                                    <div class="overflow-x-auto">
                                        <table class="min-w-full divide-y divide-gray-200">
                                            <thead class="bg-gray-50">
                                                <tr>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('organizationAdmin.activities.activity')}</th>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('organizationAdmin.activities.course')}</th>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('nav.assistants')}</th>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('assistants.table.owner')}</th>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('organizationAdmin.activities.options')}</th>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('admin.users.filters.status')}</th>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('assistants.detail.created')}</th>
                                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">{$_('admin.users.table.actions')}</th>
                                                </tr>
                                            </thead>
                                            <tbody class="bg-white divide-y divide-gray-200">
                                                {#each ltiActivities as activity}
                                                    <tr class="hover:bg-gray-50">
                                                        <td class="px-4 py-3">
                                                            <div class="text-sm font-medium text-gray-900">
                                                                {activity.activity_name || $_('organizationAdmin.activities.unnamed')}
                                                            </div>
                                                            <div class="text-xs text-gray-500 font-mono truncate max-w-[200px]" title={activity.resource_link_id}>
                                                                {activity.resource_link_id}
                                                            </div>
                                                        </td>
                                                        <td class="px-4 py-3 text-sm text-gray-700">
                                                            {activity.context_title || activity.context_id || '-'}
                                                        </td>
                                                        <td class="px-4 py-3">
                                                            <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium bg-blue-100 text-blue-800">
                                                                {$_('organizationAdmin.activities.assistants', { values: { count: activity.assistant_count || 0 } })}
                                                            </span>
                                                        </td>
                                                        <td class="px-4 py-3 text-sm text-gray-700">
                                                            {activity.owner_name || activity.owner_email || activity.configured_by_name || activity.configured_by_email || '-'}
                                                        </td>
                                                        <td class="px-4 py-3">
                                                            {#if activity.chat_visibility_enabled}
                                                                <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-purple-100 text-purple-700" title={$_('organizationAdmin.activities.transcripts')}>
                                                                    {$_('organizationAdmin.activities.visible')}
                                                                </span>
                                                            {:else}
                                                                <span class="text-xs text-gray-400">—</span>
                                                            {/if}
                                                        </td>
                                                        <td class="px-4 py-3">
                                                            <span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium {activity.status === 'active' ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'}">
                                                                {activity.status === 'active' ? $_('organizationAdmin.status.active') : activity.status === 'disabled' ? $_('organizationAdmin.status.inactive') : activity.status}
                                                            </span>
                                                        </td>
                                                        <td class="px-4 py-3 text-sm text-gray-500">
                                                            {activity.created_at ? new Date(activity.created_at * 1000).toLocaleDateString() : '-'}
                                                        </td>
                                                        <td class="px-4 py-3 text-sm">
                                                            <button
                                                                class="text-sm font-medium {activity.status === 'active' ? 'text-red-600 hover:text-red-800' : 'text-green-600 hover:text-green-800'}"
                                                                onclick={() => toggleActivityStatus(activity)}
                                                            >
                                                                {activity.status === 'active' ? $_('organizationAdmin.people.disable') : $_('organizationAdmin.people.enable')}
                                                            </button>
                                                        </td>
                                                    </tr>
                                                {/each}
                                            </tbody>
                                        </table>
                                    </div>
                                {/if}
                            {/if}
                        </div>
                    </div>
                </div>
            {/if}

            <!-- Settings View -->
            {#if currentView === 'settings'}
                <div class="mb-6">
                    <!-- Organization Header for Settings -->
                    {#if dashboardData}
                        <div class="bg-white border-l-4 border-brand shadow-sm rounded-lg mb-4">
                            <div class="px-4 py-3">
                                <div class="flex items-center justify-between">
                                    <div>
                                        <h1 class="text-xl font-semibold text-gray-900">{dashboardData.organization.name}</h1>
                                        <p class="text-sm text-gray-600">{$_('organizationAdmin.settings.title')}</p>
                                    </div>
                                    <div class="text-right text-sm text-gray-500">
                                        {#if targetOrgSlug}
                                            <div class="text-xs text-brand mb-1">
                                                <svg class="inline h-3 w-3 mr-1" fill="currentColor" viewBox="0 0 20 20">
                                                    <path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clip-rule="evenodd"></path>
                                                </svg>
                                                {$_('organizationAdmin.overview.system')}
                                            </div>
                                        {/if}
                                        {$_('organizationAdmin.status.id', { values: { slug: dashboardData.organization.slug } })}
                                    </div>
                                </div>
                            </div>
                        </div>
                    {/if}
                    
                    <h2 class="text-2xl font-semibold text-gray-800 mb-4">{$_('organizationAdmin.settings.configuration')}</h2>

                    {#if settingsError}
                        <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                            <span class="block sm:inline">{settingsError}</span>
                        </div>
                    {/if}

                    {#if isLoadingSettings}
                        <div class="text-center py-12">
                            <div class="inline-block animate-spin rounded-full h-8 w-8 border-b-2 border-brand"></div>
                            <p class="mt-2 text-gray-600">{$_('organizationAdmin.settings.loading')}</p>
                        </div>
                    {:else}
                        <!-- Settings Sub-Navigation -->
                        <div class="bg-white shadow-sm rounded-lg mb-4">
                            <div class="border-b border-gray-200">
                                <nav class="flex flex-wrap -mb-px" aria-label={$_('organizationAdmin.settings.tabs')}>
                                    <button
                                        class="px-6 py-3 border-b-2 font-medium text-sm transition-colors duration-200 {settingsSubView === 'general' ? 'border-brand text-brand' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                                        onclick={() => { settingsSubView = 'general'; }}
                                    >
                                        {$_('organizationAdmin.settings.general')}
                                    </button>
                                    <button
                                        class="px-6 py-3 border-b-2 font-medium text-sm transition-colors duration-200 {settingsSubView === 'api' ? 'border-brand text-brand' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                                        onclick={async () => { 
                                            settingsSubView = 'api';
                                            if (!apiSettingsLoaded) {
                                                await fetchApiSettings();
                                            }
                                            if (!dashboardData) {
                                                await fetchDashboard();
                                            }
                                        }}
                                    >
                                        API
                                    </button>
                                    <button
                                        class="px-6 py-3 border-b-2 font-medium text-sm transition-colors duration-200 {settingsSubView === 'kb' ? 'border-brand text-brand' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                                        onclick={() => { 
                                            settingsSubView = 'kb';
                                            // Lazy load KB settings only when tab is clicked
                                            if (!kbSettings.url) {
                                                fetchKbSettings();
                                            }
                                        }}
                                    >
                                        {$_('organizationAdmin.settings.knowledge')}
                                    </button>
                                    <button
                                        class="px-6 py-3 border-b-2 font-medium text-sm transition-colors duration-200 {settingsSubView === 'defaults' ? 'border-brand text-brand' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                                        onclick={() => { 
                                            settingsSubView = 'defaults';
                                            // Lazy load assistant defaults only when tab is clicked
                                            if (!assistantDefaults) {
                                                fetchAssistantDefaults();
                                            }
                                        }}
                                    >
                                        {$_('organizationAdmin.settings.defaults')}
                                    </button>
                                    <button
                                        class="px-6 py-3 border-b-2 font-medium text-sm transition-colors duration-200 {settingsSubView === 'lti-creator' ? 'border-brand text-brand' : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'}"
                                        onclick={() => { settingsSubView = 'lti-creator'; }}
                                    >
                                        {$_('admin.users.filtersOptions.ltiCreator')}
                                    </button>
                                    <button class="px-6 py-3 border-b-2 font-medium text-sm {settingsSubView === 'publication-quotas' ? 'border-brand text-brand' : 'border-transparent text-gray-500'}"
                                        onclick={() => { settingsSubView = 'publication-quotas'; }}>{$_('publicationQuota.heading')}</button>
                                    <button class="px-6 py-3 border-b-2 font-medium text-sm {settingsSubView === 'moodle' ? 'border-brand text-brand' : 'border-transparent text-gray-500'}" onclick={() => {settingsSubView='moodle';}}>Moodle</button>
                                    <button class="px-6 py-3 border-b-2 font-medium text-sm {settingsSubView === 'token-dealer' ? 'border-brand text-brand' : 'border-transparent text-gray-500'}" onclick={() => {settingsSubView='token-dealer';}}>{$_('organizationAdmin.settings.access')}</button>
                                </nav>
                            </div>
                        </div>

                        {#if settingsSubView === 'publication-quotas' && getTargetSlug()}
                            {#key getTargetSlug()}<PublicationQuotas org={getTargetSlug()} />{/key}
                        {/if}
                        {#if settingsSubView === 'moodle'}
                            {#key targetOrgSlug}<MoodleSettings org={targetOrgSlug} />{/key}
                        {/if}
                        {#if settingsSubView === 'token-dealer'}
                            {#key targetOrgSlug}<TokenDealerSettings org={targetOrgSlug} />{/key}
                        {/if}
                        <!-- General Settings Tab -->
                        {#if settingsSubView === 'general'}
                        {#if getTargetSlug()}
                            {#key getTargetSlug()}<TeamsSetting org={getTargetSlug()} />{/key}
                        {/if}
                        <!-- Signup Settings -->
                        <div class="bg-white overflow-hidden shadow rounded-lg mb-6">
                            <div class="px-4 py-5 sm:p-6">
                                <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.settings.signup')}</h3>
                                
                                <!-- Error Message -->
                                {#if signupSettingsError}
                                    <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                                        <strong class="font-bold">{$_('admin.users.errorTitle')} </strong>
                                        <span class="block sm:inline">{signupSettingsError}</span>
                                    </div>
                                {/if}
                                
                                <!-- Success Message -->
                                {#if signupSettingsSuccess}
                                    <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded relative" role="alert">
                                        <strong class="font-bold">{$_('common.success')} </strong>
                                        <span class="block sm:inline">{$_('organizationAdmin.settings.saved')}</span>
                                    </div>
                                {/if}
                                
                                <div class="space-y-4">
                                    <div class="flex items-center">
                                        <input
                                            id="signup-enabled"
                                            type="checkbox"
                                            bind:checked={newSignupSettings.signup_enabled}
                                            class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded"
                                        >
                                        <label for="signup-enabled" class="ml-2 block text-sm text-gray-900">
                                            {$_('organizationAdmin.settings.enableSignup')}
                                        </label>
                                    </div>

                                    {#if newSignupSettings.signup_enabled}
                                        <div>
                                            <label for="signup-key" class="block text-sm font-medium text-gray-700">{$_('organizationAdmin.settings.key')}</label>
                                            <input
                                                type="text"
                                                id="signup-key"
                                                bind:value={newSignupSettings.signup_key}
                                                class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                                placeholder={$_('organizationAdmin.settings.enter')}
                                                required={newSignupSettings.signup_enabled}
                                                pattern="[a-zA-Z0-9_-]+"
                                                minlength="8"
                                                maxlength="64"
                                                title={$_('organizationAdmin.settings.format')}
                                            >
                                            <p class="mt-1 text-sm text-gray-500">
                                                {$_('organizationAdmin.settings.help')}
                                            </p>
                                        </div>
                                    {/if}

                                    <button
                                        onclick={updateSignupSettings}
                                        class="bg-brand hover:bg-brand-hover text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline"
                                    >
                                        {$_('organizationAdmin.settings.update')}
                                    </button>
                                </div>
                            </div>
                        </div>
                        <OrgApiAccessSettings orgSlug={targetOrgSlug} />
                        <OrgMediaSettings orgSlug={targetOrgSlug} />
                        <OrgAdminKeys orgSlug={targetOrgSlug} />
                        {#if getConfig().features.enableLibraries}
                            <LibraryPlugins orgSlug={targetOrgSlug} />
                        {/if}
                        {/if}

                        <!-- API Configuration Tab -->
                        {#if settingsSubView === 'api'}
                        <!-- API Status Overview -->
                        {#if isLoadingDashboard}
                            <div class="bg-white overflow-hidden shadow rounded-lg mb-6">
                                <div class="px-4 py-5 sm:p-6">
                                    <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.api.title')}</h3>
                                    <div class="flex items-center justify-center py-8">
                                        <div class="inline-block animate-spin rounded-full h-6 w-6 border-b-2 border-brand mr-3"></div>
                                        <span class="text-gray-500">{$_('organizationAdmin.api.checking')}</span>
                                    </div>
                                </div>
                            </div>
                        {:else if dashboardData && dashboardData.api_status}
                            <div class="bg-white overflow-hidden shadow rounded-lg mb-6">
                                <div class="px-4 py-5 sm:p-6">
                                    <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.api.title')}</h3>
                                    
                                    <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                                        {#each Object.entries(dashboardData.api_status.providers) as [providerName, providerStatus]}
                                            <div class="border rounded-lg p-4">
                                                <div class="flex items-center justify-between mb-2">
                                                    <h4 class="font-medium text-gray-900 capitalize">{providerName}</h4>
                                                    <span class="px-2 py-1 text-xs rounded-full {
                                                        providerStatus.status === 'working' ? 'bg-green-100 text-green-800' :
                                                        providerStatus.status === 'error' ? 'bg-red-100 text-red-800' :
                                                        'bg-gray-100 text-gray-800'
                                                    }">
                                                        {providerLabel(providerStatus.status)}
                                                    </span>
                                                </div>
                                                
                                                {#if providerStatus.status === 'working'}
                                                    <div class="text-sm text-gray-600 mb-2">
                                                        {$_('organizationAdmin.overview.available', { values: { count: providerStatus.model_count } })}
                                                        {#if providerStatus.enabled_models && providerStatus.enabled_models.length > 0}
                                                            <span class="text-brand">• {$_('organizationAdmin.api.selected', { values: { count: providerStatus.enabled_models.length } })}</span>
                                                            {#if providerStatus.default_model}
                                                                <span class="text-brand">• {$_('organizationAdmin.overview.defaultModel', { values: { model: providerStatus.default_model } })}</span>
                                                            {/if}
                                                        {:else}
                                                            <span class="text-gray-500">{$_('organizationAdmin.api.noneSelected')}</span>
                                                        {/if}
                                                    </div>
                                                    
                                                    <!-- Warning message (e.g., needs model selection) -->
                                                    {#if providerStatus.warning}
                                                        <div class="bg-yellow-50 border border-yellow-200 rounded p-2 mb-2">
                                                            <div class="flex items-start">
                                                                <span class="text-yellow-500 mr-2">⚠️</span>
                                                                <span class="text-sm text-yellow-800">{providerStatus.warning}</span>
                                                            </div>
                                                            {#if providerStatus.needs_model_selection}
                                                                <div class="mt-2">
                                                                    <button
                                                                        type="button"
                                                                        class="text-xs bg-yellow-100 hover:bg-yellow-200 text-yellow-800 px-2 py-1 rounded"
                                                                        onclick={() => openModelModal(providerName, providerStatus.models || [])}
                                                                    >
                                                                        {$_('organizationAdmin.api.select')}
                                                                    </button>
                                                                </div>
                                                            {/if}
                                                        </div>
                                                    {/if}
                                                    
                                                    {#if providerStatus.models && providerStatus.models.length > 0}
                                                        <div class="text-xs text-gray-500">
                                                            <div class="max-h-20 overflow-y-auto">
                                                                {#each providerStatus.models.slice(0, 10) as model}
                                                                    <div class="py-1">{model}</div>
                                                                {/each}
                                                                {#if providerStatus.models.length > 10}
                                                                    <div class="py-1 font-medium">{$_('organizationAdmin.overview.more', { values: { count: providerStatus.models.length - 10 } })}</div>
                                                                {/if}
                                                            </div>
                                                        </div>
                                                    {/if}
                                                {:else if providerStatus.error}
                                                    <div class="text-sm text-red-600 mb-2">
                                                        <strong>{$_('admin.users.errorTitle')}</strong> {providerStatus.error}
                                                    </div>
                                                    {#if providerStatus.error_code}
                                                        <div class="text-xs text-gray-500">
                                                            {$_('organizationAdmin.api.errorCode', { values: { code: providerStatus.error_code } })}
                                                        </div>
                                                    {/if}
                                                    <!-- Show models if available even on error (e.g., model test failed but list succeeded) -->
                                                    {#if providerStatus.models && providerStatus.models.length > 0}
                                                        <div class="mt-2 pt-2 border-t border-gray-200">
                                                            <div class="text-xs text-gray-600 mb-1">
                                                                {$_('organizationAdmin.api.failed', { values: { count: providerStatus.model_count } })}
                                                            </div>
                                                            <button
                                                                type="button"
                                                                class="text-xs bg-blue-100 hover:bg-blue-200 text-blue-800 px-2 py-1 rounded"
                                                                onclick={() => openModelModal(providerName, providerStatus.models || [])}
                                                            >
                                                                {$_('organizationAdmin.api.manageLink')}
                                                            </button>
                                                        </div>
                                                    {/if}
                                                {/if}
                                                
                                                {#if providerStatus.api_base}
                                                    <div class="text-xs text-gray-400 mt-2">
                                                        {providerStatus.api_base}
                                                    </div>
                                                {/if}
                                            </div>
                                        {/each}
                                    </div>
                                    
                                    {#if Object.keys(dashboardData.api_status.providers).length === 0}
                                        <div class="text-center py-8 text-gray-500">
                                            <p>{$_('organizationAdmin.api.noProviders')}</p>
                                            <p class="text-sm mt-1">{$_('organizationAdmin.api.start')}</p>
                                        </div>
                                    {/if}
                                </div>
                            </div>
                        {:else}
                            <div class="bg-white overflow-hidden shadow rounded-lg mb-6">
                                <div class="px-4 py-5 sm:p-6">
                                    <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.api.title')}</h3>
                                    <div class="text-center py-8 text-gray-500">
                                        <p>{$_('organizationAdmin.api.unavailable')}</p>
                                        <p class="text-sm mt-1">{$_('organizationAdmin.api.instructions')}</p>
                                    </div>
                                </div>
                            </div>
                        {/if}

                        <!-- API Settings -->
                        <div class="bg-white overflow-hidden shadow rounded-lg">
                            <div class="px-4 py-5 sm:p-6">
                                <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.api.configuration')}</h3>
                                {#if apiSettingsError}
                                    <div class="mb-4 p-3 bg-red-50 text-red-800 border border-red-300 rounded" role="alert">
                                        {apiSettingsError}
                                        {#if !apiSettingsLoaded}
                                            <button type="button" class="ml-2 underline" onclick={fetchApiSettings} disabled={isLoadingApiSettings}>{$_('organizationAdmin.api.retry')}</button>
                                        {/if}
                                    </div>
                                {/if}
                                {#if isLoadingApiSettings}<p role="status">{$_('organizationAdmin.api.loading')}</p>{/if}
                                {#if apiSettingsSuccess}<p class="mb-4 text-green-800" role="status">{$_('organizationAdmin.api.saved')}</p>{/if}

                                
                                <div class="space-y-4">
                                    <div>
                                        <label for="openai-key" class="block text-sm font-medium text-gray-700">{$_('organizationAdmin.api.key')}</label>
                                        <input
                                            type="password"
                                            id="openai-key"
                                            bind:value={newApiSettings.openai_api_key}
                                            class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                            placeholder={apiSettings.openai_api_key_set ? "••••••••••••••••" : $_('organizationAdmin.api.enter')}
                                            onchange={() => newApiSettings.openai_api_key && addPendingChange($_('organizationAdmin.changes.key'))}
                                        >
                                        <p class="mt-1 text-sm text-gray-500">
                                            {#if apiSettings.openai_api_key_set}
                                                {$_('organizationAdmin.api.replace')}
                                            {:else}
                                                {$_('organizationAdmin.api.enable')}
                                            {/if}
                                        </p>
                                    </div>

                                    <div>
                                        <label for="openai-base-url" class="block text-sm font-medium text-gray-700">{$_('organizationAdmin.api.baseUrl')}</label>
                                        <input
                                            type="url"
                                            id="openai-base-url"
                                            bind:value={newApiSettings.openai_base_url}
                                            class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                            placeholder={apiSettings.openai_default_base_url || "https://api.openai.com/v1"}
                                            disabled={!apiSettingsLoaded || isSavingApiSettings}
                                            onchange={() => addPendingChange($_('organizationAdmin.changes.address'))}
                                        >
                                        <p class="mt-1 text-sm text-gray-500">
                                            {#if apiSettingsLoaded}
                                                {$_('organizationAdmin.api.defaultUrl', { values: { url: apiSettings.openai_default_base_url } })}
                                                {#if apiSettings.openai_base_url_is_default}{$_('organizationAdmin.api.usesDefault')}{/if}
                                            {:else}
                                                {$_('organizationAdmin.api.loadFirst')}
                                            {/if}
                                        </p>
                                    </div>

                                    <div>
                                        <label for="ollama-base-url" class="block text-sm font-medium text-gray-700">{$_('organizationAdmin.api.ollamaUrl')}</label>
                                        <input
                                            type="url"
                                            id="ollama-base-url"
                                            bind:value={newApiSettings.ollama_base_url}
                                            class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                            placeholder="http://localhost:11434"
                                        >
                                        <p class="mt-1 text-sm text-gray-500">
                                            {$_('organizationAdmin.api.ollamaHelp')}
                                        </p>
                                    </div>

                                    <!-- Model Selection -->
                                    <div>
                                        <h4 class="block text-sm font-medium text-gray-700 mb-3">{$_('organizationAdmin.api.selection')}</h4>
                                        <p class="text-sm text-gray-500 mb-4">
                                            {$_('organizationAdmin.api.choose')}
                                        </p>
                                        
                                        <!-- Show loading state while checking API status -->
                                        {#if isLoadingDashboard}
                                            <div class="border rounded-lg p-6 bg-gray-50">
                                                <div class="flex items-center justify-center">
                                                    <div class="inline-block animate-spin rounded-full h-5 w-5 border-b-2 border-brand mr-3"></div>
                                                    <span class="text-gray-500">{$_('organizationAdmin.api.loadingModels')}</span>
                                                </div>
                                            </div>
                                        <!-- Use fresh models from API status check (dashboardData) as primary source -->
                                        {:else if dashboardData?.api_status?.providers && Object.keys(dashboardData.api_status.providers).length > 0}
                                            {#each Object.entries(dashboardData.api_status.providers) as [providerName, providerStatus]}
                                                {@const freshModels = providerStatus.models || []}
                                                <div class="mb-6 border rounded-lg p-4">
                                                    <div class="flex items-center justify-between mb-3">
                                                        <h4 class="font-medium text-gray-900 capitalize">{providerName}</h4>
                                                        <button
                                                            type="button"
                                                            class="bg-brand hover:bg-brand-hover px-3 py-1 text-sm text-white rounded"
                                                            onclick={() => openModelModal(providerName, freshModels)}
                                                        >
                                                            {$_('organizationAdmin.api.manage')}
                                                        </button>
                                                    </div>
                                                    
                                                    <div class="text-sm text-gray-600 mb-2">
                                                        {$_('organizationAdmin.api.enabled', { values: { count: newApiSettings.selected_models?.[providerName]?.length || 0, total: freshModels.length } })}
                                                    </div>
                                                    
                                                    <div class="bg-gray-50 rounded p-3 max-h-32 overflow-y-auto">
                                                        {#if newApiSettings.selected_models?.[providerName]?.length > 0}
                                                            <div class="flex flex-wrap gap-1">
                                                                {#each newApiSettings.selected_models[providerName] as model}
                                                                    <span class="inline-block px-2 py-1 text-xs bg-brand/10 text-brand rounded">
                                                                        {model}
                                                                    </span>
                                                                {/each}
                                                            </div>
                                                        {:else}
                                                            <p class="text-gray-500 text-sm italic">{$_('organizationAdmin.overview.none')}</p>
                                                        {/if}
                                                    </div>

                                                    <!-- Default Model Selection - uses selected_models which user can choose from fresh models -->
                                                    {#if newApiSettings.selected_models?.[providerName]?.length > 0}
                                                        <div class="mt-3">
                                                            <label for="default-model-{providerName}" class="block text-sm font-medium text-gray-700 mb-2">
                                                                {$_('organizationAdmin.api.default')}
                                                            </label>
                                                            <select
                                                                id="default-model-{providerName}"
                                                                bind:value={newApiSettings.default_models[providerName]}
                                                                class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                                                                onchange={() => addPendingChange($_('organizationAdmin.changes.default', { values: { provider: providerName } }))}
                                                            >
                                                                <option value="">{$_('organizationAdmin.api.chooseDefault')}</option>
                                                                {#each newApiSettings.selected_models[providerName] as model}
                                                                    <option value={model}>{model}</option>
                                                                {/each}
                                                            </select>
                                                            <p class="mt-1 text-xs text-gray-500">
                                                                {$_('organizationAdmin.api.defaultHelp')}
                                                            </p>
                                                        </div>
                                                    {/if}
                                                </div>
                                            {/each}
                                        {:else if apiSettings.available_models && Object.keys(apiSettings.available_models || {}).length > 0}
                                            <!-- Fallback to cached apiSettings if dashboard not loaded -->
                                            {#each Object.entries(apiSettings.available_models) as [providerName, models]}
                                                <div class="mb-6 border rounded-lg p-4">
                                                    <div class="flex items-center justify-between mb-3">
                                                        <h4 class="font-medium text-gray-900 capitalize">{providerName}</h4>
                                                        <button
                                                            type="button"
                                                            class="bg-brand hover:bg-brand-hover px-3 py-1 text-sm text-white rounded"
                                                            onclick={() => openModelModal(providerName, models)}
                                                        >
                                                            {$_('organizationAdmin.api.manage')}
                                                        </button>
                                                    </div>
                                                    
                                                    <div class="text-sm text-gray-600 mb-2">
                                                        {$_('organizationAdmin.api.enabled', { values: { count: newApiSettings.selected_models?.[providerName]?.length || 0, total: models.length } })}
                                                        <span class="text-yellow-600 text-xs ml-2">{$_('organizationAdmin.api.cached')}</span>
                                                    </div>
                                                    
                                                    <div class="bg-gray-50 rounded p-3 max-h-32 overflow-y-auto">
                                                        {#if newApiSettings.selected_models?.[providerName]?.length > 0}
                                                            <div class="flex flex-wrap gap-1">
                                                                {#each newApiSettings.selected_models[providerName] as model}
                                                                    <span class="inline-block px-2 py-1 text-xs bg-brand/10 text-brand rounded">
                                                                        {model}
                                                                    </span>
                                                                {/each}
                                                            </div>
                                                        {:else}
                                                            <p class="text-gray-500 text-sm italic">{$_('organizationAdmin.overview.none')}</p>
                                                        {/if}
                                                    </div>

                                                    <!-- Default Model Selection -->
                                                    {#if newApiSettings.selected_models?.[providerName]?.length > 0}
                                                        <div class="mt-3">
                                                            <label for="default-model-{providerName}" class="block text-sm font-medium text-gray-700 mb-2">
                                                                {$_('organizationAdmin.api.default')}
                                                            </label>
                                                            <select
                                                                id="default-model-{providerName}"
                                                                bind:value={newApiSettings.default_models[providerName]}
                                                                class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent"
                                                                onchange={() => addPendingChange($_('organizationAdmin.changes.default', { values: { provider: providerName } }))}
                                                            >
                                                                <option value="">{$_('organizationAdmin.api.chooseDefault')}</option>
                                                                {#each newApiSettings.selected_models[providerName] as model}
                                                                    <option value={model}>{model}</option>
                                                                {/each}
                                                            </select>
                                                            <p class="mt-1 text-xs text-gray-500">
                                                                {$_('organizationAdmin.api.defaultHelp')}
                                                            </p>
                                                        </div>
                                                    {/if}
                                                </div>
                                            {/each}
                                        {:else}
                                            <div class="border rounded-lg p-6 bg-gray-50">
                                                <div class="text-center text-gray-500">
                                                    <svg class="mx-auto h-10 w-10 text-gray-400 mb-3" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 012-2m0 0V5a2 2 0 012-2h6a2 2 0 012 2v2M7 7h10" />
                                                    </svg>
                                                    <p class="font-medium">{$_('organizationAdmin.api.noProviders')}</p>
                                                    <p class="text-sm mt-1">{$_('organizationAdmin.api.credentials')}</p>
                                                </div>
                                            </div>
                                        {/if}
                                    </div>

                                    {#if apiSettingsLoaded && ollamaChoices && ollamaChoices.rows.length}
                                        <ContextWindows choices={ollamaChoices} busy={isSavingApiSettings} change={editWindow} />
                                    {/if}

                                    {#key targetOrgSlug}<AgentSettings org={targetOrgSlug} />{/key}

                                    <!-- Global Model Configurations -->
                                    <div class="mt-8 space-y-6">
                                        <h3 class="text-lg font-semibold text-gray-900 border-b pb-2">
                                            {modelLabel('heading', "Global Model Configuration")}
                                        </h3>
                                        <p class="text-sm text-gray-600">
                                            {modelLabel('intro', "Choose defaults for this organization from the enabled models.")}
                                        </p>

                                        <!-- Global Default Model Configuration -->
                                        <div class="p-4 bg-indigo-50 border border-indigo-200 rounded-md">
                                            <h4 class="text-md font-semibold text-indigo-900 mb-3">
                                                {modelLabel('global', "Global Default Model")}
                                            </h4>
                                            <p class="text-sm text-indigo-700 mb-4">
                                                {modelLabel('globalHint', "When no model is specified, this model takes precedence over provider defaults.")}
                                            </p>
                                            
                                            <div class="grid grid-cols-2 gap-4">
                                                <!-- Provider Selection -->
                                                <div>
                                                    <label for="global-default-provider" class="block text-sm font-medium text-gray-700 mb-2">
                                                        {modelLabel('provider', "Provider")}
                                                    </label>
                                                    <select
                                                        id="global-default-provider"
                                                        bind:value={newApiSettings.global_default_model.provider}
                                                        class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-indigo-500"
                                                        onchange={() => {
                                                            // Reset model when provider changes
                                                            newApiSettings.global_default_model.model = '';
                                                            addPendingChange($_('organizationAdmin.changes.provider'));
                                                        }}
                                                    >
                                                        <option value="">{modelLabel('noProvider', "None")}</option>
                                                        {#each Object.keys(newApiSettings.selected_models || {}) as providerName}
                                                            {#if newApiSettings.selected_models[providerName]?.length > 0}
                                                                <option value={providerName}>{providerName}</option>
                                                            {/if}
                                                        {/each}
                                                    </select>
                                                </div>
                                                
                                                <!-- Model Selection -->
                                                <div>
                                                    <label for="global-default-model" class="block text-sm font-medium text-gray-700 mb-2">
                                                        {modelLabel('model', "Model")}
                                                    </label>
                                                    <select
                                                        id="global-default-model"
                                                        bind:value={newApiSettings.global_default_model.model}
                                                        class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-indigo-500"
                                                        disabled={!newApiSettings.global_default_model.provider}
                                                        onchange={() => addPendingChange($_('organizationAdmin.changes.model'))}
                                                    >
                                                        <option value="">{modelLabel('choose', "Select a model")}</option>
                                                        {#if newApiSettings.global_default_model.provider && newApiSettings.selected_models[newApiSettings.global_default_model.provider]}
                                                            {#each newApiSettings.selected_models[newApiSettings.global_default_model.provider] as model}
                                                                <option value={model}>{model}</option>
                                                            {/each}
                                                        {/if}
                                                    </select>
                                                </div>
                                            </div>
                                            
                                            {#if newApiSettings.global_default_model.provider && newApiSettings.global_default_model.model}
                                                <div class="mt-3 p-2 bg-indigo-100 border border-indigo-300 rounded text-sm text-indigo-900">
                                                    ✓ {modelLabel('current', "Selected model")}
                                                    <strong>{newApiSettings.global_default_model.provider}/{newApiSettings.global_default_model.model}</strong>
                                                </div>
                                            {:else}
                                                <div class="mt-3 p-2 bg-gray-50 border border-gray-200 rounded text-sm text-gray-600">
                                                    {modelLabel('unset', "No global model selected. Provider defaults apply.")}
                                                </div>
                                            {/if}
                                        </div>

                                        <!-- Small Fast Model Configuration -->
                                        <div class="mt-6 p-4 bg-blue-50 border border-blue-200 rounded-md">
                                            <h4 class="text-md font-semibold text-blue-900 mb-3">
                                                {modelLabel('fast', "Small Fast Model (Optional)")}
                                            </h4>
                                            <p class="text-sm text-blue-700 mb-4">
                                                {modelLabel('fastHint', "Plugins can use a smaller model for tasks such as rewriting queries, classification or data extraction.")}
                                            </p>
                                            
                                            <div class="grid grid-cols-2 gap-4">
                                                <!-- Provider Selection -->
                                                <div>
                                                    <label for="small-fast-provider" class="block text-sm font-medium text-gray-700 mb-2">
                                                        {modelLabel('provider', "Provider")}
                                                    </label>
                                                    <select
                                                        id="small-fast-provider"
                                                        bind:value={newApiSettings.small_fast_model.provider}
                                                        class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                                                        onchange={() => {
                                                            // Reset model when provider changes
                                                            newApiSettings.small_fast_model.model = '';
                                                            addPendingChange($_('organizationAdmin.changes.fastProvider'));
                                                        }}
                                                    >
                                                        <option value="">{modelLabel('noProvider', "None")}</option>
                                                        {#each Object.keys(newApiSettings.selected_models || {}) as providerName}
                                                            {#if newApiSettings.selected_models[providerName]?.length > 0}
                                                                <option value={providerName}>{providerName}</option>
                                                            {/if}
                                                        {/each}
                                                    </select>
                                                </div>
                                                
                                                <!-- Model Selection -->
                                                <div>
                                                    <label for="small-fast-model" class="block text-sm font-medium text-gray-700 mb-2">
                                                        {modelLabel('model', "Model")}
                                                    </label>
                                                    <select
                                                        id="small-fast-model"
                                                        bind:value={newApiSettings.small_fast_model.model}
                                                        class="w-full px-3 py-2 border border-gray-300 rounded-md focus:outline-none focus:ring-2 focus:ring-blue-500"
                                                        disabled={!newApiSettings.small_fast_model.provider}
                                                        onchange={() => addPendingChange($_('organizationAdmin.changes.fast'))}
                                                    >
                                                        <option value="">{modelLabel('choose', "Select a model")}</option>
                                                        {#if newApiSettings.small_fast_model.provider && newApiSettings.selected_models[newApiSettings.small_fast_model.provider]}
                                                            {#each newApiSettings.selected_models[newApiSettings.small_fast_model.provider] as model}
                                                                <option value={model}>{model}</option>
                                                            {/each}
                                                        {/if}
                                                    </select>
                                                </div>
                                            </div>
                                            
                                            {#if newApiSettings.small_fast_model.provider && newApiSettings.small_fast_model.model}
                                                <div class="mt-3 p-2 bg-green-50 border border-green-200 rounded text-sm text-green-800">
                                                    ✓ {modelLabel('current', "Selected model")}
                                                    <strong>{newApiSettings.small_fast_model.provider}/{newApiSettings.small_fast_model.model}</strong>
                                                </div>
                                            {:else}
                                                <div class="mt-3 p-2 bg-gray-50 border border-gray-200 rounded text-sm text-gray-600">
                                                    {modelLabel('fastUnset', "No separate model selected for these tasks.")}
                                                </div>
                                            {/if}
                                        </div>
                                    </div>

                                    <!-- Pending Changes Indicator -->
                                    {#if hasUnsavedChanges}
                                        <div class="mb-4 p-3 bg-yellow-50 border-l-4 border-yellow-400 rounded">
                                            <div class="flex items-center">
                                                <div class="flex-shrink-0">
                                                    <svg class="h-5 w-5 text-yellow-400" viewBox="0 0 20 20" fill="currentColor">
                                                        <path fill-rule="evenodd" d="M8.257 3.099c.765-1.36 2.722-1.36 3.486 0l5.58 9.92c.75 1.334-.213 2.98-1.742 2.98H4.42c-1.53 0-2.493-1.646-1.743-2.98l5.58-9.92zM11 13a1 1 0 11-2 0 1 1 0 012 0zm-1-8a1 1 0 00-1 1v3a1 1 0 002 0V6a1 1 0 00-1-1z" clip-rule="evenodd" />
                                                    </svg>
                                                </div>
                                                <div class="ml-3">
                                                    <p class="text-sm text-yellow-700 font-medium">
                                                        {$_('organizationAdmin.api.pending')}
                                                    </p>
                                                    <div class="mt-1 text-sm text-yellow-600">
                                                        {#each pendingChanges as change}
                                                            <div class="flex items-center">
                                                                <span class="inline-block w-1 h-1 bg-yellow-600 rounded-full mr-2"></span>
                                                                {change}
                                                            </div>
                                                        {/each}
                                                    </div>
                                                    <p class="mt-2 text-sm text-yellow-600">
                                                        {$_('organizationAdmin.api.commitHelp')}
                                                    </p>
                                                </div>
                                            </div>
                                        </div>
                                    {/if}

                                    <button
                                        onclick={updateApiSettings}
                                        disabled={!apiSettingsLoaded || isSavingApiSettings || !!ollamaChoices?.invalid}
                                        class="text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline transition-all duration-200 hover:opacity-90 {hasUnsavedChanges ? 'ring-2 ring-green-300' : ''}"
                                        style="background-color: {hasUnsavedChanges ? '#16a34a' : '#2271b3'};"
                                    >
                                        {isSavingApiSettings ? $_('organizationAdmin.api.saving') : hasUnsavedChanges ? $_('organizationAdmin.api.commit') : $_('organizationAdmin.api.update')}
                                    </button>
                                </div>
                            </div>
                        </div>
                        <OrgImageSettings orgSlug={targetOrgSlug} changed={() => usersLoaded = false} />
                        {/if}

                        <!-- Knowledge Base Settings Tab -->
                        {#if settingsSubView === 'kb'}
                        <div class="bg-white overflow-hidden shadow rounded-lg">
                            <div class="px-4 py-5 sm:p-6">
                                <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">Knowledge Base Server</h3>
                                <p class="text-sm text-gray-600 mb-4">
                                    Configure the Knowledge Base server connection for RAG (Retrieval-Augmented Generation) functionality.
                                    Connection will be tested before saving.
                                </p>

                                <!-- Error Message -->
                                {#if kbSettingsError}
                                    <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                                        <strong class="font-bold">Error: </strong>
                                        <span class="block sm:inline">{kbSettingsError}</span>
                                    </div>
                                {/if}

                                <!-- Success Message -->
                                {#if kbSettingsSuccess}
                                    <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded relative" role="alert">
                                        <strong class="font-bold">Success! </strong>
                                        <span class="block sm:inline">KB server settings updated successfully.</span>
                                    </div>
                                {/if}

                                <!-- Connection Test Result -->
                                {#if kbTestResult}
                                    <div class="mb-4 {kbTestResult.success ? 'bg-green-100 border-green-400 text-green-700' : 'bg-red-100 border-red-400 text-red-700'} border px-4 py-3 rounded relative" role="alert">
                                        <strong class="font-bold">{kbTestResult.success ? '✅ Success' : '❌ Failed'}</strong>
                                        <span class="block sm:inline mt-1">{kbTestResult.message}</span>
                                        {#if kbTestResult.success && kbTestResult.version}
                                            <div class="text-sm mt-1">Server Version: {kbTestResult.version}</div>
                                        {/if}
                                    </div>
                                {/if}

                                <div class="space-y-4">
                                    <!-- KB Server URL -->
                                    <div>
                                        <label for="kb-url" class="block text-sm font-medium text-gray-700">KB Server URL *</label>
                                        <input
                                            type="text"
                                            id="kb-url"
                                            bind:value={newKbSettings.url}
                                            class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                            placeholder="http://kb:9090"
                                            required
                                            oninput={() => kbTestResult = null}
                                        >
                                        <p class="mt-1 text-sm text-gray-500">
                                            URL of the Knowledge Base server (e.g., http://kb:9090 or http://192.168.1.100:9090)
                                        </p>
                                    </div>

                                    <!-- KB Server API Key -->
                                    <div>
                                        <div class="flex items-center justify-between mb-1">
                                            <label for="kb-api-key" class="block text-sm font-medium text-gray-700">API Key</label>
                                            {#if kbSettings.api_key_set || newKbSettings.api_key}
                                            <button
                                                type="button"
                                                class="text-sm text-brand hover:text-brand-hover"
                                                onclick={() => showKbApiKey = !showKbApiKey}
                                            >
                                                {showKbApiKey ? 'Hide' : 'Show'} API Key
                                            </button>
                                            {/if}
                                        </div>
                                        <input
                                            type={showKbApiKey ? 'text' : 'password'}
                                            id="kb-api-key"
                                            bind:value={newKbSettings.api_key}
                                            class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                            placeholder={kbSettings.api_key_set ? '••••••••••••••••' : 'Enter API key'}
                                            oninput={() => {
                                                kbTestResult = null;
                                                // Auto-show API key when user starts typing
                                                if (newKbSettings.api_key && !showKbApiKey) {
                                                    showKbApiKey = true;
                                                }
                                            }}
                                        >
                                        <p class="mt-1 text-sm text-gray-500">
                                            {#if kbSettings.api_key_set}
                                                API key is currently set. {showKbApiKey ? 'You can view it above.' : 'Click "Show API Key" to view or leave empty to keep existing.'}
                                            {:else}
                                                Enter the API key for KB server authentication.
                                            {/if}
                                        </p>
                                    </div>

                                    <!-- Advanced Options Checkbox -->
                                    <div class="flex items-center">
                                        <input
                                            id="show-kb-advanced"
                                            type="checkbox"
                                            bind:checked={showKbAdvanced}
                                            class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded"
                                        >
                                        <label for="show-kb-advanced" class="ml-2 block text-sm text-gray-900">
                                            Show advanced options
                                        </label>
                                    </div>

                                    {#if showKbAdvanced}
                                    <!-- Embedding API Key (NEW - at top of advanced options) -->
                                    <div>
                                        <div class="flex items-center justify-between mb-1">
                                            <label for="kb-embedding-api-key" class="block text-sm font-medium text-gray-700">
                                                Embedding API Key (Optional)
                                                <span class="ml-1 text-gray-400 cursor-help" title="Set or update the API key used for embeddings (e.g., OpenAI). Requires KB Server connection to be configured first.">ℹ️</span>
                                            </label>
                                            {#if kbEmbeddingsConfig.apikey_configured || newKbSettings.embedding_api_key}
                                            <button
                                                type="button"
                                                class="text-sm text-brand hover:text-brand-hover"
                                                onclick={() => showEmbeddingApiKey = !showEmbeddingApiKey}
                                            >
                                                {showEmbeddingApiKey ? 'Hide' : 'Show'} API Key
                                            </button>
                                            {/if}
                                        </div>

                                        {#if !kbSettings.url}
                                        <!-- Warning when KB server is not configured -->
                                        <div class="mb-3 p-3 bg-blue-50 border border-blue-200 rounded-md">
                                            <div class="flex items-start">
                                                <span class="text-blue-600 mr-2">ℹ️</span>
                                                <div class="flex-1">
                                                    <p class="text-sm text-blue-800 font-medium">KB Server Connection Required</p>
                                                    <p class="mt-1 text-xs text-blue-700">
                                                        Before setting an embedding API key, you must first configure and save the KB Server URL and API Key above, then click "Update KB Settings".
                                                    </p>
                                                </div>
                                            </div>
                                        </div>
                                        {/if}

                                        <input
                                            type={showEmbeddingApiKey ? 'text' : 'password'}
                                            id="kb-embedding-api-key"
                                            bind:value={newKbSettings.embedding_api_key}
                                            class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand disabled:bg-gray-100 disabled:cursor-not-allowed"
                                            placeholder={kbEmbeddingsConfig.apikey_configured ? '••••••••••••••••••••••••••••' : 'Enter embedding API key'}
                                            disabled={!kbSettings.url}
                                            oninput={() => {
                                                kbTestResult = null;
                                                // Auto-show API key when user starts typing
                                                if (newKbSettings.embedding_api_key && !showEmbeddingApiKey) {
                                                    showEmbeddingApiKey = true;
                                                }
                                                // Track if field is dirty (different from original)
                                                embeddingApiKeyDirty = newKbSettings.embedding_api_key !== embeddingApiKeyOriginal;
                                            }}
                                        >
                                        <p class="mt-1 text-sm text-gray-500">
                                            {#if kbEmbeddingsConfig.apikey_configured}
                                                API key is currently set on KB server ({kbEmbeddingsConfig.config_source === 'file' ? 'persisted config' : 'from env vars'}). {showEmbeddingApiKey ? 'You can view it above.' : 'Click "Show API Key" to view or leave empty to keep existing.'}
                                            {:else}
                                                Enter the API key for embeddings service (e.g., OpenAI). This will be set on the KB server.
                                            {/if}
                                        </p>
                                        
                                        <!-- Conditional: Bulk Update Checkbox (only show when key is dirty) -->
                                        {#if embeddingApiKeyDirty}
                                        <div class="mt-3 p-3 bg-yellow-50 border border-yellow-200 rounded-md">
                                            <div class="flex items-start">
                                                <input
                                                    id="apply-to-all-kb"
                                                    type="checkbox"
                                                    bind:checked={applyToAllKbChecked}
                                                    class="h-4 w-4 text-brand focus:ring-brand border-gray-300 rounded mt-0.5"
                                                >
                                                <div class="ml-3">
                                                    <label for="apply-to-all-kb" class="block text-sm font-medium text-gray-900 cursor-pointer">
                                                        Apply this key to all existing knowledge bases in this organization
                                                    </label>
                                                    <p class="mt-1 text-xs text-yellow-700 flex items-start">
                                                        <span class="mr-1">⚠️</span>
                                                        <span>This will update the embedding API key for all knowledge base collections. Use this when rotating API keys.</span>
                                                    </p>
                                                </div>
                                            </div>
                                        </div>
                                        {/if}
                                        
                                        <div class="mt-2 flex gap-2">
                                            <button
                                                type="button"
                                                onclick={saveKbEmbeddingsConfig}
                                                class="text-sm bg-gray-100 hover:bg-gray-200 text-gray-700 px-3 py-1 rounded disabled:opacity-50 disabled:cursor-not-allowed"
                                                disabled={isUpdatingKbEmbeddingsConfig || !newKbSettings.embedding_api_key || !kbSettings.url}
                                                title={!kbSettings.url ? 'Please save KB Server connection first' : !newKbSettings.embedding_api_key ? 'Please enter an API key' : 'Save embedding API key to KB server'}
                                            >
                                                {isUpdatingKbEmbeddingsConfig ? '🔄 Saving...' : '💾 Save to KB Server'}
                                            </button>
                                            {#if kbEmbeddingsConfig.config_source === 'file'}
                                                <button
                                                    type="button"
                                                    class="text-sm text-gray-500 hover:text-gray-700 underline"
                                                    onclick={() => { showResetKbConfigModal = true; }}
                                                >
                                                    Reset to Env
                                                </button>
                                            {/if}
                                        </div>
                                        {#if kbEmbeddingsConfigError}
                                            <p class="mt-1 text-sm text-red-600">{kbEmbeddingsConfigError}</p>
                                        {/if}

                                        {#if applyToAllKbResult}
                                            <p class="mt-2 text-sm text-green-700">{applyToAllKbResult}</p>
                                        {/if}
                                    </div>

                                    <!-- Embedding Model -->
                                    <div>
                                        <label for="kb-embedding-model" class="block text-sm font-medium text-gray-700">Embedding Model (Optional)</label>
                                        <input
                                            type="text"
                                            id="kb-embedding-model"
                                            bind:value={newKbSettings.embedding_model}
                                            class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                            placeholder="all-MiniLM-L6-v2"
                                        >
                                        <p class="mt-1 text-sm text-gray-500">
                                            Default embedding model for new collections (leave empty for KB server default)
                                        </p>
                                    </div>

                                    <!-- Collection Defaults -->
                                    <fieldset class="mb-2">
                                        <legend class="block text-sm font-medium text-gray-700 mb-2">Collection Defaults (Optional)</legend>
                                        <div class="grid grid-cols-2 gap-4">
                                            <div>
                                                <label for="kb-chunk-size" class="block text-xs font-medium text-gray-600">Chunk Size</label>
                                                <input
                                                    type="number"
                                                    id="kb-chunk-size"
                                                    bind:value={newKbSettings.collection_defaults.chunk_size}
                                                    class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                                    min="100"
                                                    max="5000"
                                                >
                                            </div>
                                            <div>
                                                <label for="kb-chunk-overlap" class="block text-xs font-medium text-gray-600">Chunk Overlap</label>
                                                <input
                                                    type="number"
                                                    id="kb-chunk-overlap"
                                                    bind:value={newKbSettings.collection_defaults.chunk_overlap}
                                                    class="mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand"
                                                    min="0"
                                                    max="1000"
                                                >
                                            </div>
                                        </div>
                                        <p class="mt-1 text-sm text-gray-500">
                                            Default chunking parameters for new collections
                                        </p>
                                    </fieldset>
                                    {/if}

                                    <!-- Action Buttons -->
                                    <div class="flex gap-3">
                                        <button
                                            type="button"
                                            onclick={testKbConnection}
                                            class="bg-gray-200 hover:bg-gray-300 text-gray-800 font-semibold py-2 px-4 rounded focus:outline-none focus:shadow-outline disabled:opacity-50"
                                            disabled={isTesting || !newKbSettings.url}
                                        >
                                            {isTesting ? '🔄 Testing...' : '🔌 Test Connection'}
                                        </button>
                                        <button
                                            onclick={updateKbSettings}
                                            class="bg-brand hover:bg-brand-hover text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline disabled:opacity-50"
                                            disabled={isTesting || !newKbSettings.url}
                                        >
                                            Update KB Settings
                                        </button>
                                    </div>

                                    <p class="mt-2 text-xs text-gray-500">
                                        💡 <strong>Tip:</strong> You can test the current configuration by clicking "Test Connection" without entering a new API key.
                                    </p>
                                    <p class="mt-1 text-xs text-gray-500">
                                        ⚠️ Connection will be tested automatically before saving. Changes will not be saved if the test fails.
                                    </p>
                                </div>
                            </div>
                        </div>
                        {/if}

                        <!-- Assistant Defaults Tab -->
                        {#if settingsSubView === 'defaults'}
                        <!-- Assistant Defaults (Organization-Scoped) -->
                        <div class="bg-white overflow-hidden shadow rounded-lg mt-6">
                            <div class="px-4 py-5 sm:p-6">
                                <h3 class="text-lg leading-6 font-medium text-gray-900 mb-4">{$_('organizationAdmin.settings.defaults')}</h3>
                                <p class="text-sm text-gray-600 mb-4">{$_('organizationAdmin.defaults.help')}</p>

                                {#if assistantDefaultsError}
                                    <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                                        <span class="block sm:inline">{assistantDefaultsError}</span>
                                    </div>
                                {/if}

                                {#if assistantDefaultsSuccess}
                                    <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded relative" role="alert">
                                        <span class="block sm:inline">{$_('organizationAdmin.defaults.saved')}</span>
                                    </div>
                                {/if}

                                <div class="space-y-3">
                                    <label for="assistant-defaults-json" class="block text-sm font-medium text-gray-700">assistant_defaults (JSON)</label>
                                    <textarea
                                        id="assistant-defaults-json"
                                        class="font-mono text-sm mt-1 block w-full border border-gray-300 rounded-md px-3 py-2 shadow-sm focus:outline-none focus:ring-brand focus:border-brand min-h-[280px]"
                                        bind:value={assistantDefaultsJson}
                                        placeholder={assistantDefaultsPlaceholder}
                                    ></textarea>

                                    <div class="flex items-center gap-3">
                                        <button
                                            class="bg-brand hover:bg-brand-hover text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline disabled:opacity-50"
                                            onclick={updateAssistantDefaults}
                                            disabled={isLoadingAssistantDefaults}
                                        >
                                            {$_('organizationAdmin.defaults.save')}
                                        </button>
                                        <button
                                            class="bg-gray-200 hover:bg-gray-300 text-gray-800 font-semibold py-2 px-4 rounded focus:outline-none focus:shadow-outline"
                                            onclick={fetchAssistantDefaults}
                                        >
                                            {$_('organizationAdmin.defaults.reload')}
                                        </button>
                                    </div>
                                    <p class="text-xs text-gray-500">{$_('organizationAdmin.defaults.tip')}</p>
                                </div>
                            </div>
                        </div>
                        {/if}

                        <!-- LTI Creator Settings Tab -->
                        {#if settingsSubView === 'lti-creator'}
                            {#key targetOrgSlug}
                                <LtiAccessSettings org={targetOrgSlug} />
                                <LtiCreatorSettings org={targetOrgSlug} slug={dashboardData?.organization?.slug} />
                                <OrgCreatorCodes org={targetOrgSlug} />
                            {/key}
                        {/if}
                    {/if}
                </div>
            {/if}

        </div>
    </main>
</div>

<!-- Apply Embedding Key To All KBs Confirmation Modal -->
{#if showApplyToAllKbConfirmation}
    <div class="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50 flex items-center justify-center">
        <div class="relative mx-auto p-5 border w-full max-w-md shadow-lg rounded-md bg-white">
            <div class="mt-3">
                <div class="mx-auto flex items-center justify-center h-12 w-12 rounded-full bg-yellow-100">
                    <svg class="h-6 w-6 text-yellow-600" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                    </svg>
                </div>

                <h3 class="text-lg leading-6 font-medium text-gray-900 text-center mt-4">
                    Apply embedding API key to all knowledge bases?
                </h3>

                <div class="mt-4 text-center">
                    <p class="text-sm text-gray-600">
                        This will update the embedding API key for <strong>all existing KB collections</strong> in this organization.
                    </p>
                    <div class="mt-4 bg-yellow-50 border-l-4 border-yellow-400 p-3 rounded">
                        <p class="text-sm text-gray-700">
                            Use this when rotating keys. Model/vendor/endpoint are unchanged — only the key is updated.
                        </p>
                    </div>
                </div>

                <div class="flex items-center justify-between mt-6 gap-3">
                    <button
                        type="button"
                        onclick={cancelApplyToAllKb}
                        class="flex-1 bg-gray-300 hover:bg-gray-400 text-gray-800 font-semibold py-2 px-4 rounded focus:outline-none focus:shadow-outline disabled:opacity-50"
                        disabled={isApplyingToAllKb || isUpdatingKbEmbeddingsConfig}
                    >
                        Cancel
                    </button>
                    <button
                        type="button"
                        onclick={confirmApplyToAllKb}
                        class="flex-1 bg-yellow-600 hover:bg-yellow-700 text-white font-semibold py-2 px-4 rounded focus:outline-none focus:shadow-outline disabled:opacity-50"
                        disabled={isApplyingToAllKb || isUpdatingKbEmbeddingsConfig}
                    >
                        {isApplyingToAllKb ? 'Applying...' : 'Apply to All KBs'}
                    </button>
                </div>
            </div>
        </div>
    </div>
{/if}

<!-- Create User Modal (Shared Component) -->
<UserForm
    isOpen={isCreateUserModalOpen}
    isSuperAdmin={false}
    {newUser}
    isCreating={isCreatingUser}
    error={createUserError}
    success={createUserSuccess}
    onSubmit={handleCreateUser}
    onClose={closeCreateUserModal}
    onUserChange={(user) => { newUser = user; }}
/>

<!-- Change Password Modal (Shared Component) -->
<ChangePasswordModal
    isOpen={isChangePasswordModalOpen}
    userName={passwordChangeData.user_name}
    userEmail={passwordChangeData.user_email}
    newPassword={passwordChangeData.new_password}
    isChanging={isChangingPassword}
    error={changePasswordError}
    success={changePasswordSuccess}
    onSubmit={handleChangePassword}
    onClose={closeChangePasswordModal}
    onPasswordChange={(pwd) => { passwordChangeData.new_password = pwd; }}
/>

<!-- Disable User Modal - from delete button (Shared Component) -->
<UserActionModal
    isOpen={isDeleteUserModalOpen && userToDelete !== null}
    action="disable"
    isBulk={false}
    targetUser={userToDelete}
    isProcessing={isDeletingUser}
    error={deleteUserError}
    onConfirm={confirmDeleteUser}
    onClose={closeDeleteUserModal}
/>

<!-- Single User Disable Modal - from toggle (Shared Component) -->
<UserActionModal
    isOpen={showSingleUserDisableModal && userToToggle !== null}
    action="disable"
    isBulk={false}
    targetUser={userToToggle}
    isProcessing={isTogglingUser}
    error={toggleUserError}
    onConfirm={confirmToggleUserDisable}
    onClose={closeSingleUserModal}
/>

<!-- Single User Enable Modal - from toggle (Shared Component) -->
<UserActionModal
    isOpen={showSingleUserEnableModal && userToToggle !== null}
    action="enable"
    isBulk={false}
    targetUser={userToToggle}
    isProcessing={isTogglingUser}
    error={toggleUserError}
    onConfirm={confirmToggleUserEnable}
    onClose={closeSingleUserModal}
/>

<!-- Bulk Disable Users Modal (Shared Component) -->
<UserActionModal
    isOpen={isBulkDisableModalOpen}
    action="disable"
    isBulk={true}
    selectedCount={selectedUsers.length}
    isProcessing={isBulkProcessing}
    error={bulkActionError}
    onConfirm={confirmBulkDisable}
    onClose={closeBulkDisableModal}
/>

<!-- Bulk Enable Users Modal (Shared Component) -->
<UserActionModal
    isOpen={isBulkEnableModalOpen}
    action="enable"
    isBulk={true}
    selectedCount={selectedUsers.length}
    isProcessing={isBulkProcessing}
    error={bulkActionError}
    onConfirm={confirmBulkEnable}
    onClose={closeBulkEnableModal}
/>

<!-- Model Selection Modal -->
{#if isModelModalOpen}
    <div class="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50">
        <div class="relative top-20 mx-auto p-5 border w-11/12 max-w-4xl shadow-lg rounded-md bg-white">
            <div class="mt-3">
                <!-- Modal Header -->
                <div class="flex items-center justify-between mb-4">
                    <h3 class="text-lg font-medium text-gray-900 capitalize">
                        {$_('organizationAdmin.models.title', { values: { provider: modalProviderName } })}
                    </h3>
                    <button
                        type="button"
                        class="text-gray-400 hover:text-gray-600"
                        onclick={closeModelModal}
                        aria-label={$_('organizationAdmin.models.close')}
                    >
                        <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                        </svg>
                    </button>
                </div>

                <!-- Modal Content -->
                <div class="grid grid-cols-1 md:grid-cols-5 gap-4 h-96">
                    <!-- Enabled Models (Left) -->
                    <div class="md:col-span-2 border rounded-lg p-4">
                        <div class="flex items-center justify-between mb-3">
                            <h4 class="font-medium text-gray-900">{$_('organizationAdmin.models.enabled')}</h4>
                            <span class="text-sm text-gray-500">({modalEnabledModels.length})</span>
                        </div>
                        
                        <!-- Search for enabled models -->
                        <input
                            type="text"
                            placeholder={$_('organizationAdmin.models.searchEnabled')}
                            class="w-full mb-3 px-3 py-2 border border-gray-300 rounded-md text-sm"
                            bind:value={enabledSearchTerm}
                        />
                        
                        <!-- Enabled models list -->
                        <div class="border rounded max-h-64 overflow-y-auto">
                            {#each modalEnabledModels.filter(model => model.toLowerCase().includes(enabledSearchTerm.toLowerCase())) as model}
                                <label class="flex items-center p-2 hover:bg-gray-50 border-b last:border-b-0">
                                    <input
                                        type="checkbox"
                                        class="mr-2 h-4 w-4 text-blue-600 focus:ring-blue-500 border-gray-300 rounded"
                                        checked={selectedEnabledModels.includes(model)}
                                        onchange={(e) => {
                                            if (e.target.checked) {
                                                selectedEnabledModels = [...selectedEnabledModels, model];
                                            } else {
                                                selectedEnabledModels = selectedEnabledModels.filter(m => m !== model);
                                            }
                                        }}
                                    />
                                    <span class="text-sm truncate" title={model}>{model}</span>
                                </label>
                            {/each}
                            {#if modalEnabledModels.length === 0}
                                <div class="p-4 text-center text-gray-500 text-sm">
                                    {$_('organizationAdmin.overview.none')}
                                </div>
                            {/if}
                        </div>
                    </div>

                    <!-- Transfer Buttons (Center) -->
                    <div class="flex flex-col justify-center items-center space-y-2">
                        <button
                            type="button"
                            class="bg-brand hover:bg-brand-hover px-3 py-2 text-white rounded disabled:opacity-50"
                            onclick={moveAllToEnabled}
                            disabled={modalDisabledModels.length === 0}
                            title={$_('organizationAdmin.models.enableAll')}
                        >
                            &lt;&lt;
                        </button>
                        <button
                            type="button"
                            class="bg-brand hover:bg-brand-hover px-3 py-2 text-white rounded disabled:opacity-50"
                            onclick={moveSelectedToEnabled}
                            disabled={selectedDisabledModels.length === 0}
                            title={$_('organizationAdmin.models.enableSelected')}
                        >
                            &lt;
                        </button>
                        <button
                            type="button"
                            class="px-3 py-2 bg-red-600 text-white rounded hover:bg-red-700 disabled:opacity-50"
                            onclick={moveSelectedToDisabled}
                            disabled={selectedEnabledModels.length === 0}
                            title={$_('organizationAdmin.models.disableSelected')}
                        >
                            &gt;
                        </button>
                        <button
                            type="button"
                            class="px-3 py-2 bg-red-600 text-white rounded hover:bg-red-700 disabled:opacity-50"
                            onclick={moveAllToDisabled}
                            disabled={modalEnabledModels.length === 0}
                            title={$_('organizationAdmin.models.disableAll')}
                        >
                            &gt;&gt;
                        </button>
                    </div>

                    <!-- Available Models (Right) -->
                    <div class="md:col-span-2 border rounded-lg p-4">
                        <div class="flex items-center justify-between mb-3">
                            <h4 class="font-medium text-gray-900">{$_('organizationAdmin.models.available')}</h4>
                            <span class="text-sm text-gray-500">({modalDisabledModels.length})</span>
                        </div>
                        
                        <!-- Search for available models -->
                        <input
                            type="text"
                            placeholder={$_('organizationAdmin.models.searchAvailable')}
                            class="w-full mb-3 px-3 py-2 border border-gray-300 rounded-md text-sm"
                            bind:value={disabledSearchTerm}
                        />
                        
                        <!-- Available models list -->
                        <div class="border rounded max-h-64 overflow-y-auto">
                            {#each modalDisabledModels.filter(model => model.toLowerCase().includes(disabledSearchTerm.toLowerCase())) as model}
                                <label class="flex items-center p-2 hover:bg-gray-50 border-b last:border-b-0">
                                    <input
                                        type="checkbox"
                                        class="mr-2 h-4 w-4 text-blue-600 focus:ring-blue-500 border-gray-300 rounded"
                                        checked={selectedDisabledModels.includes(model)}
                                        onchange={(e) => {
                                            if (e.target.checked) {
                                                selectedDisabledModels = [...selectedDisabledModels, model];
                                            } else {
                                                selectedDisabledModels = selectedDisabledModels.filter(m => m !== model);
                                            }
                                        }}
                                    />
                                    <span class="text-sm truncate" title={model}>{model}</span>
                                </label>
                            {/each}
                            {#if modalDisabledModels.length === 0}
                                <div class="p-4 text-center text-gray-500 text-sm">
                                    {$_('organizationAdmin.models.allEnabled')}
                                </div>
                            {/if}
                        </div>
                    </div>
                </div>

                <!-- Modal Footer -->
                <div class="flex items-center justify-end mt-6 pt-4 border-t space-x-3">
                    <button
                        type="button"
                        class="px-4 py-2 bg-gray-300 text-gray-700 rounded hover:bg-gray-400"
                        onclick={closeModelModal}
                    >
                        {$_('common.cancel')}
                    </button>
                        <button
                            type="button"
                            class="bg-brand hover:bg-brand-hover px-4 py-2 text-white rounded"
                            onclick={saveModelSelection}
                        >
                            {$_('common.saveChanges')}
                        </button>
                </div>
            </div>
        </div>
    </div>
{/if}


<!-- Assistant Sharing Modal -->
{#if showSharingModal && modalAssistant}
    <AssistantSharingModal
        assistant={modalAssistant}
        token={$user.token}
        onClose={closeAssistantSharingModal}
        onSaved={handleSharingModalSaved}
    />
{/if}

<!-- Reset KB Embeddings Config Modal -->
<ConfirmationModal
    bind:isOpen={showResetKbConfigModal}
    title="Reset KB Configuration"
    message="Reset to environment variables? This will remove the persisted configuration and use the defaults from your environment settings."
    confirmText="Reset"
    variant="warning"
    onconfirm={async () => {
        await updateKbEmbeddingsConfig();
        showResetKbConfigModal = false;
    }}
    oncancel={() => { showResetKbConfigModal = false; }}
/>

<style>
    /* Custom scrollbar styles */
    .overflow-x-auto::-webkit-scrollbar {
        height: 8px;
    }
    
    .overflow-x-auto::-webkit-scrollbar-track {
        background: #f1f1f1;
        border-radius: 4px;
    }
    
    .overflow-x-auto::-webkit-scrollbar-thumb {
        background: #c1c1c1;
        border-radius: 4px;
    }
    
    .overflow-x-auto::-webkit-scrollbar-thumb:hover {
        background: #a8a8a8;
    }
</style>
