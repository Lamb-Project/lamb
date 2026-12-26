<script>
    import { onMount, onDestroy } from 'svelte';
    import { browser } from '$app/environment';
    import { page } from '$app/stores'; // Import page store to read URL params
    import { goto } from '$app/navigation';
    import { base } from '$app/paths';
    import { _ } from '$lib/i18n'; // Assuming i18n setup
    import axios from 'axios';
    import { getApiUrl } from '$lib/config';
    import CourseTool from '$lib/components/admin/CourseTool.svelte';
    import { user } from '$lib/stores/userStore'; // Import user store for auth token
    import * as adminService from '$lib/services/adminService'; // Import admin service for bulk operations
    import ConfirmationModal from '$lib/components/modals/ConfirmationModal.svelte';
    import OrganizationMigration from '$lib/components/admin/migration/OrganizationMigration.svelte';
    import NotificationModal from '$lib/components/modals/NotificationModal.svelte';
    
    // Import filtering/pagination components
    import Pagination from '$lib/components/common/Pagination.svelte';
    import FilterBar from '$lib/components/common/FilterBar.svelte';
    
    // Import admin components
    import AdminDashboard from '$lib/components/admin/AdminDashboard.svelte';
    import ServiceLog from '$lib/components/admin/ServiceLog.svelte';
    import LtiAccessSettings from '$lib/components/admin/LtiAccessSettings.svelte';
    import UserDashboard from '$lib/components/UserDashboard.svelte';
    import UserForm from '$lib/components/admin/shared/UserForm.svelte';
    import ChangePasswordModal from '$lib/components/admin/shared/ChangePasswordModal.svelte';
    import UserActionModal from '$lib/components/admin/shared/UserActionModal.svelte';
    import { beginTakeover } from '$lib/session/takeover';
    import { takeoverText, fill } from '$lib/utils/takeoverText';
    import { locale as takeoverLocale } from 'svelte-i18n';
    import { teamText } from '$lib/utils/teams';
    import OrgForm from '$lib/components/admin/OrgForm.svelte';
    import Lti13Settings from '$lib/components/admin/Lti13Settings.svelte';

    // --- State Management ---
    /** @type {'dashboard' | 'users' | 'organizations' | 'lti-settings' | 'user-detail' | 'cost-management'} */
    let currentView = $state('dashboard'); // Default view is dashboard
    let localeLoaded = $state(true); // Assume loaded for now
    
    // Current user data for self-disable prevention
    /** @type {any} */
    let currentUserData = $state(null);

    // --- User Detail State ---
    /** @type {any} */
    let userDetailProfile = $state(null);
    let isLoadingUserDetail = $state(false);
    /** @type {string | null} */
    let userDetailError = $state(null);
    /** @type {number | null} */
    let userDetailId = $state(null);

    // --- Users Management State ---
    let usersTotalCount = $state(0);
    /** @type {Array<any>} */
    let displayUsers = $state([]); // Filtered/paginated users (for display)
    let isLoadingUsers = $state(false);
    /** @type {string | null} */
    let usersError = $state(null);
    
    // Users filtering state
    let usersSearch = $state('');
    let usersFilterType = $state('');
    let usersFilterEnabled = $state('');
    let usersFilterOrg = $state('');
    
    // Users sorting state
    let usersSortBy = $state('id');
    let usersSortOrder = $state('asc');
    
    // Users pagination state
    let usersPage = $state(1);
    let usersPerPage = $state(10);
    let usersTotalPages = $state(1);
    let usersTotalItems = $state(0);
    
    // Keep reference to users for table (will point to displayUsers)
    let users = $derived(displayUsers);
    
    // --- Bulk Selection State ---
    let selectedUsers = $derived(users.filter(u => u.selected).map(u => u.id));

    // --- Enable/Disable Confirmation Modals ---
    let showDisableConfirm = $state(false);
    let showEnableConfirm = $state(false);
    let actionType = $state(''); // 'single' or 'bulk'
    /** @type {any | null} */
    let targetUser = $state(null);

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

    // --- Create User Modal State ---
    let isCreateUserModalOpen = $state(false);
    /** @type {import('svelte').ComponentProps<typeof UserForm>['newUser']} */
    let newUser = $state({
        email: '',
        name: '',
        password: '',
        role: 'user', // Default role
        organization_id: null, // Default to no organization selected
    });
    let isCreatingUser = $state(false);
    /** @type {string | null} */
    let createUserError = $state(null);
    let createUserSuccess = $state(false);
    
    // --- Organizations for User Creation ---
    /** @type {Array<{id: number, name: string, slug: string, is_system: boolean}>} */
    let organizationsForUsers = $state([]);
    let isLoadingOrganizationsForUsers = $state(false);
    /** @type {string | null} */
    let organizationsForUsersError = $state(null);

    // --- Change Password Modal State ---
    let isChangePasswordModalOpen = $state(false);
    let passwordChangeData = $state({
        email: '',
        new_password: ''
    });
    let isChangingPassword = $state(false);
    /** @type {string | null} */
    let changePasswordError = $state(null);
    let changePasswordSuccess = $state(false);
    let selectedUserName = $state('');

    // --- Dashboard System Stats State ---
    /** @type {any | null} */
    let systemStats = $state(null);
    let isLoadingStats = $state(false);
    /** @type {string | null} */
    let statsError = $state(null);

    // --- Organizations Management State ---
    /** @type {Array<any>} */
    let organizations = $state([]);
    let isLoadingOrganizations = $state(false);
    /** @type {string | null} */
    let organizationsError = $state(null);
    
    // Delete organization modal state
    let showDeleteOrgModal = $state(false);
    /** @type {string | null} */
    let orgToDelete = $state(null);
    let isDeletingOrg = $state(false);

    // --- Create Organization Modal State ---
    // Note: Form state is now managed by OrgForm component
    let isCreateOrgModalOpen = $state(false);

    // --- View Organization Config Modal State ---
    let isViewConfigModalOpen = $state(false);
    /** @type {any | null} */
    let selectedOrg = $state(null);
    /** @type {any | null} */
    let selectedOrgConfig = $state(null);
    let isLoadingOrgConfig = $state(false);
    /** @type {string | null} */
    let configError = $state(null);

    // --- Organization Members Modal State ---
    let isMembersModalOpen = $state(false);
    /** @type {any | null} */
    let membersModalOrg = $state(null);
    /** @type {Array<any>} */
    let orgMembers = $state([]);
    let isLoadingMembers = $state(false);
    /** @type {string | null} */
    let membersError = $state(null);
    let isUpdatingRole = $state(false);
    /** @type {string | null} */
    let roleUpdateSuccess = $state(null);

    // --- Cost Management State ---
    /** @type {Array<any>} */
    let costData = $state([]);
    const emptyTeamCosts = { cost_usd: 0, total_tokens: 0, prompt_tokens: 0, completion_tokens: 0 };
    let teamCosts = $state(emptyTeamCosts);
    let isLoadingCostData = $state(false);
    /** @type {string | null} */
    let costDataError = $state(null);
    let costSearch = $state('');

    let filteredCostData = $derived(costData.filter(a => {
        if (!costSearch) return true;
        const q = costSearch.toLowerCase();
        return (
            (a.name || '').toLowerCase().includes(q) ||
            (a.owner || '').toLowerCase().includes(q) ||
            (a.organization_name || '').toLowerCase().includes(q) ||
            (a.model_name || '').toLowerCase().includes(q)
        );
    }));

    let costTotals = $derived({
        total_cost: costData.reduce((s, a) => s + (a.cost_usd || 0), teamCosts.cost_usd),
        total_tokens: costData.reduce((s, a) => s + (a.total_tokens || 0), teamCosts.total_tokens),
        prompt_tokens: costData.reduce((s, a) => s + (a.prompt_tokens || 0), teamCosts.prompt_tokens),
        completion_tokens: costData.reduce((s, a) => s + (a.completion_tokens || 0), teamCosts.completion_tokens),
    });

    // --- Quota Edit Modal State ---
    /** @type {any | null} */
    let quotaEditAssistant = $state(null); // the assistant row being edited
    let quotaEditEnabled = $state(false);
    let quotaEditLimitStr = $state(''); // string representation of cost_limit_usd (empty = unlimited)
    let quotaEditAlertThresholdsStr = $state(''); // comma-separated percentage thresholds
    let isSavingQuota = $state(false);
    /** @type {string | null} */
    let quotaSaveError = $state(null);
    /** @type {string | null} */
    let quotaSaveSuccess = $state(null);

    let priceInput = $state(/** @type {number | null} */ (null));
    let priceOutput = $state(/** @type {number | null} */ (null));
    let isSavingPrice = $state(false);

    // Without a price LAMB cannot count the cost of a model, nor apply a limit in USD.
    async function saveModelPrice() {
        const { provider, model_name } = quotaEditAssistant;
        isSavingPrice = true;
        quotaSaveError = null;
        try {
            await axios.put(getApiUrl('/admin/model-price'),
                { provider, model: model_name, input_per_1m: priceInput, output_per_1m: priceOutput },
                { headers: { 'Authorization': `Bearer ${getAuthToken()}` } });
            costData = costData.map(a => a.provider === provider && a.model_name === model_name
                ? { ...a, price_known: true } : a);
            if (quotaEditAssistant) quotaEditAssistant = { ...quotaEditAssistant, price_known: true };
        } catch (err) {
            const detail = axios.isAxiosError(err) ? err.response?.data?.detail : null;
            quotaSaveError = typeof detail === 'string' ? detail : $_('admin.costManagement.price.failed');
        } finally {
            isSavingPrice = false;
        }
    }

    /** @param {any} assistant */
    function openQuotaEditModal(assistant) {
        priceInput = priceOutput = null;
        quotaEditAssistant = assistant;
        quotaEditEnabled = !!assistant.quota_enabled;
        quotaEditLimitStr = assistant.cost_limit_usd != null ? String(assistant.cost_limit_usd) : '';
        const thresholds = assistant.alert_thresholds || [];
        quotaEditAlertThresholdsStr = thresholds.length > 0 ? thresholds.join(', ') : '';
        quotaSaveError = null;
        quotaSaveSuccess = null;
    }

    function closeQuotaEditModal() {
        quotaEditAssistant = null;
        quotaSaveError = null;
        quotaSaveSuccess = null;
    }

    async function saveQuota() {
        if (!quotaEditAssistant) return;
        isSavingQuota = true;
        quotaSaveError = null;
        quotaSaveSuccess = null;
        try {
            const token = getAuthToken();
            if (!token) throw new Error('Authentication token not found.');
            const limitVal = String(quotaEditLimitStr ?? '').trim();
            /** @type {number | null} */
            const cost_limit_usd = limitVal === '' ? null : parseFloat(limitVal);
            if (limitVal !== '' && (cost_limit_usd === null || isNaN(cost_limit_usd) || cost_limit_usd <= 0)) {
                quotaSaveError = 'Cost limit must be a positive number (or leave blank for unlimited).';
                return;
            }

            // Parse alert thresholds
            let alert_thresholds = [];
            const thresholdsVal = String(quotaEditAlertThresholdsStr ?? '').trim();
            if (thresholdsVal !== '') {
                const parts = thresholdsVal.split(',').map(s => parseFloat(s.trim()));
                if (parts.some(isNaN) || parts.some(p => p <= 0)) {
                    quotaSaveError = 'Alert thresholds must be a comma-separated list of positive numbers (e.g. 50, 80).';
                    return;
                }
                alert_thresholds = parts;
            }

            const response = await axios.put(
                getApiUrl(`/admin/assistant/${quotaEditAssistant.id}/quota`),
                { enabled: quotaEditEnabled, cost_limit_usd, alert_thresholds },
                { headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' } }
            );
            // Patch the row in costData
            const updated = response.data;
            costData = costData.map(a => a.id === quotaEditAssistant.id
                ? {
                    ...a,
                    quota_enabled: updated.quota.enabled,
                    cost_limit_usd: updated.quota.cost_limit_usd,
                    alert_thresholds: updated.quota.alert_thresholds || [],
                    quota_exceeded: updated.quota_exceeded,
                    cost_usd: updated.spend_usd,
                }
                : a
            );
            quotaSaveSuccess = 'Quota saved successfully.';
            setTimeout(() => { closeQuotaEditModal(); }, 1200);
        } catch (err) {
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                quotaSaveError = err.response.data.detail;
            } else if (err instanceof Error) {
                quotaSaveError = err.message;
            } else {
                quotaSaveError = 'Failed to save quota.';
            }
        } finally {
            isSavingQuota = false;
        }
    }



    /** @param {string} key @param {string} fallback */
    function toolText(key, fallback) {
        return $takeoverLocale ? $_('admin.courseTool.' + key, { default: fallback }) : fallback;
    }

    // --- URL Handling ---
    /** @type {Function|null} */
    let unsubscribePage = null;
    /** @type {Function|null} */
    let unsubscribeUser = null;

    // --- Navigation Functions ---
    function showDashboard() {
        currentView = 'dashboard';
        goto(`${base}/admin`, { replaceState: true });
        // Fetch system stats when dashboard is shown
        fetchSystemStats();
    }

    function showUsers() {
        currentView = 'users';
        goto(`${base}/admin?view=users`, { replaceState: true });
    }

    function showLtiSettings() {
        currentView = 'lti-settings';
        goto(`${base}/admin?view=lti-settings`, { replaceState: true });
    }

    function showCostManagement() {
        currentView = 'cost-management';
        goto(`${base}/admin?view=cost-management`, { replaceState: true });
        fetchCostData();
    }

    async function fetchCostData() {
        if (isLoadingCostData) return;
        isLoadingCostData = true;
        costDataError = null;
        try {
            const token = getAuthToken();
            if (!token) throw new Error('Authentication token not found.');
            const response = await axios.get(getApiUrl('/admin/cost-overview'), {
                headers: { 'Authorization': `Bearer ${token}` }
            });
            costData = response.data?.assistants || [];
            teamCosts = response.data?.team_totals ?? emptyTeamCosts;
        } catch (err) {
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                costDataError = err.response.data.detail;
            } else if (err instanceof Error) {
                costDataError = err.message;
            } else {
                costDataError = 'Failed to load cost data.';
            }
            costData = [];
            teamCosts = emptyTeamCosts;
        } finally {
            isLoadingCostData = false;
        }
    }


    function showOrganizations() {
        currentView = 'organizations';
        goto(`${base}/admin?view=organizations`, { replaceState: true });
        // Always fetch organizations when this view is explicitly selected
        fetchOrganizations();
    }

    /**
     * Navigate to user detail view for a specific user
     * @param {number} userId
     */
    function showUserDetail(userId) {
        currentView = 'user-detail';
        userDetailId = userId;
        goto(`${base}/admin?view=user-detail&id=${userId}`, { replaceState: true });
        fetchUserDetail(userId);
    }

    /**
     * Fetch user profile/detail for the admin user-detail view
     * @param {number} userId
     */
    async function fetchUserDetail(userId) {
        isLoadingUserDetail = true;
        userDetailError = null;
        userDetailProfile = null;
        try {
            const token = $user?.token;
            if (!token) throw new Error('Not authenticated');
            const profile = await adminService.getUserProfile(token, userId);
            userDetailProfile = profile;
        } catch (err) {
            userDetailError = err instanceof Error ? err.message : String(err);
        } finally {
            isLoadingUserDetail = false;
        }
    }

    // --- Modal Functions ---
    function openCreateUserModal() {
        // Reset form state
        newUser = {
            email: '',
            name: '',
            password: '',
            role: 'user',
            organization_id: null,
        };
        createUserError = null;
        createUserSuccess = false;
        isCreateUserModalOpen = true;
        
        // Fetch organizations for the dropdown
        fetchOrganizationsForUsers();
    }

    function closeCreateUserModal() {
        isCreateUserModalOpen = false;
        // Clear any previous state
        createUserError = null;
    }

    /**
     * Open the change password modal for a specific user
     * @param {string} email - User's email
     * @param {string} name - User's name for display
     */
    function openChangePasswordModal(email, name) {
        // Reset form state
        passwordChangeData = {
            email: email,
            new_password: ''
        };
        selectedUserName = name;
        changePasswordError = null;
        changePasswordSuccess = false;
        isChangePasswordModalOpen = true;
    }

    function closeChangePasswordModal() {
        isChangePasswordModalOpen = false;
        // Clear any previous state
        changePasswordError = null;
        selectedUserName = '';
    }

    // User enable/disable functions for system admin  
    // --- Bulk Selection Functions ---
    function handleSelectAll() {
        const selectAllCheckbox = /** @type {HTMLInputElement|null} */ (document.querySelector('input[aria-label="Select all users"]'));
        if (selectAllCheckbox?.checked) {
            // Select all users except current user
            users.forEach(u => {
                if (!(currentUserData && currentUserData.email === u.email)) {
                    u.selected = true;
                }
            });
        } else {
            users.forEach(u => u.selected = false);
        }
    }

    function clearSelection() {
        users.forEach(u => u.selected = false);
    }

    // --- Enable/Disable Dialog Functions ---
    /**
     * @param {any} user
     */
    function showDisableDialog(user) {
        targetUser = user;
        actionType = 'single';
        showDisableConfirm = true;
    }

    /**
     * @param {any} user
     */
    function showEnableDialog(user) {
        targetUser = user;
        actionType = 'single';
        showEnableConfirm = true;
    }

    function handleBulkDisable() {
        if (selectedUsers.length === 0) return;
        actionType = 'bulk';
        showDisableConfirm = true;
    }

    function handleBulkEnable() {
        if (selectedUsers.length === 0) return;
        actionType = 'bulk';
        showEnableConfirm = true;
    }

    async function confirmDisable() {
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found');
            }

            if (actionType === 'single') {
                await adminService.disableUser(token, targetUser.id);
                console.log(`User ${targetUser.email} disabled`);
                showNotification('success', 'User Disabled', `User ${targetUser.name} has been disabled successfully.`);
            } else {
                const result = await adminService.disableUsersBulk(token, selectedUsers);
                console.log(`Disabled ${result.disabled} user(s)`);
                showNotification('success', 'Users Disabled', `Successfully disabled ${result.disabled} user(s)${result.failed > 0 ? `. Failed: ${result.failed}` : ''}`);
            }
            
            clearSelection();
            await fetchUsers(); // Refresh list
        } catch (error) {
            console.error('Failed to disable user(s):', error);
            showNotification('error', 'Error', error.message || 'Failed to disable user(s)');
        } finally {
            showDisableConfirm = false;
            targetUser = null;
        }
    }

    async function confirmEnable() {
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found');
            }

            if (actionType === 'single') {
                await adminService.enableUser(token, targetUser.id);
                console.log(`User ${targetUser.email} enabled`);
                showNotification('success', 'User Enabled', `User ${targetUser.name} has been enabled successfully.`);
            } else {
                const result = await adminService.enableUsersBulk(token, selectedUsers);
                console.log(`Enabled ${result.enabled} user(s)`);
                showNotification('success', 'Users Enabled', `Successfully enabled ${result.enabled} user(s)${result.failed > 0 ? `. Failed: ${result.failed}` : ''}`);
            }
            
            clearSelection();
            await fetchUsers(); // Refresh list
        } catch (error) {
            console.error('Failed to enable user(s):', error);
            showNotification('error', 'Error', error.message || 'Failed to enable user(s)');
        } finally {
            showEnableConfirm = false;
            targetUser = null;
        }
    }

    /**
     * @param {any} user
     */
    async function toggleUserStatusAdmin(user) {
        // Use the new modal-based approach
        if (user.enabled) {
            showDisableDialog(user);
        } else {
            showEnableDialog(user);
        }
    }

    // --- Delete User Dialog Functions ---
    let showDeleteConfirm = $state(false);
    let deleteTargetUser = $state(/** @type {any | null} */ (null));
    let userDependencies = $state(/** @type {any | null} */ (null));
    let isCheckingDependencies = $state(false);

    /**
     * @param {any} user
     */
    async function showDeleteDialog(user) {
        deleteTargetUser = user;
        isCheckingDependencies = true;
        showDeleteConfirm = true;
        
        // Check if user has dependencies
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found');
            }
            
            userDependencies = await adminService.checkUserDependencies(token, user.id);
        } catch (error) {
            console.error('Error checking user dependencies:', error);
            userDependencies = null;
        } finally {
            isCheckingDependencies = false;
        }
    }

    async function confirmDelete() {
        if (!deleteTargetUser) return;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found');
            }

            await adminService.deleteUser(token, deleteTargetUser.id);
            console.log(`User ${deleteTargetUser.email} deleted`);
            showNotification('success', 'User Deleted', `User ${deleteTargetUser.name} has been deleted successfully.`);
            
            await fetchUsers(); // Refresh list
        } catch (err) {
            const error = err instanceof Error ? err : new Error('Unknown error');
            console.error('Failed to delete user:', error);
            showNotification('error', 'Error', error.message || 'Failed to delete user');
        } finally {
            showDeleteConfirm = false;
            deleteTargetUser = null;
            userDependencies = null;
        }
    }

    function closeDeleteDialog() {
        showDeleteConfirm = false;
        deleteTargetUser = null;
        userDependencies = null;
    }

    function openCreateOrgModal() {
        // Form state is now managed by OrgForm component
        isCreateOrgModalOpen = true;
    }

    function closeCreateOrgModal() {
        isCreateOrgModalOpen = false;
    }

    /**
     * Open the view configuration modal for a specific organization
     * @param {any} org - Organization object
     */
    function openViewConfigModal(org) {
        selectedOrg = org;
        selectedOrgConfig = null;
        configError = null;
        isViewConfigModalOpen = true;
        fetchOrganizationConfig(org.slug);
    }

    function closeViewConfigModal() {
        isViewConfigModalOpen = false;
        selectedOrg = null;
        selectedOrgConfig = null;
        configError = null;
    }

    /**
     * Navigate to organization admin interface for a specific organization
     * @param {any} org - Organization object
     */
    function administerOrganization(org) {
        // Navigate to org-admin with organization parameter
        goto(`${base}/org-admin?org=${org.slug}`);
    }

    // --- Organization Members Management ---

    /**
     * Open the members modal for an organization
     * @param {any} org - Organization object
     */
    function openMembersModal(org) {
        membersModalOrg = org;
        orgMembers = [];
        membersError = null;
        roleUpdateSuccess = null;
        isMembersModalOpen = true;
        fetchOrgMembers(org.slug);
    }

    /**
     * Close the members modal
     */
    function closeMembersModal() {
        isMembersModalOpen = false;
        membersModalOrg = null;
        orgMembers = [];
        membersError = null;
        roleUpdateSuccess = null;
    }

    /**
     * Fetch members for an organization
     * @param {string} orgSlug - Organization slug
     */
    async function fetchOrgMembers(orgSlug) {
        isLoadingMembers = true;
        membersError = null;
        try {
            const token = getAuthToken();
            if (!token) throw new Error('Authentication required');
            
            const response = await axios.get(getApiUrl(`/admin/org-admin/users?org=${orgSlug}`), {
                headers: { 'Authorization': `Bearer ${token}` }
            });
            
            if (response.data && Array.isArray(response.data)) {
                orgMembers = response.data;
            } else {
                throw new Error('Invalid response');
            }
        } catch (err) {
            console.error('Error fetching org members:', err);
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                membersError = err.response.data.detail;
            } else if (err instanceof Error) {
                membersError = err.message;
            } else {
                membersError = 'Failed to load organization members.';
            }
        } finally {
            isLoadingMembers = false;
        }
    }

    /**
     * Update a member's role in an organization
     * @param {number} userId - User ID
     * @param {string} newRole - New role ('admin' or 'member')
     */
    async function updateMemberRole(userId, newRole) {
        if (!membersModalOrg) return;
        
        isUpdatingRole = true;
        roleUpdateSuccess = null;
        membersError = null;
        
        try {
            const token = getAuthToken();
            if (!token) throw new Error('Authentication required');
            
            const response = await axios.put(
                getApiUrl(`/admin/organizations/${membersModalOrg.slug}/members/${userId}/role`),
                { role: newRole },
                { headers: { 'Authorization': `Bearer ${token}`, 'Content-Type': 'application/json' } }
            );
            
            if (response.data?.success) {
                roleUpdateSuccess = response.data.message;
                // Refresh the members list
                await fetchOrgMembers(membersModalOrg.slug);
                // Clear success message after 3 seconds
                setTimeout(() => { roleUpdateSuccess = null; }, 3000);
            }
        } catch (err) {
            console.error('Error updating member role:', err);
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                membersError = err.response.data.detail;
            } else if (err instanceof Error) {
                membersError = err.message;
            } else {
                membersError = 'Failed to update user role.';
            }
        } finally {
            isUpdatingRole = false;
        }
    }

    // --- Form Handling ---
    /**
     * @param {SubmitEvent} e - The form submission event
     */
    async function handleCreateUser(e) {
        e.preventDefault();
        
        // Read values directly from DOM via FormData (more reliable with automated testing)
        const form = /** @type {HTMLFormElement} */ (e.target);
        const formDataObj = new FormData(form);
        const email = /** @type {string} */ (formDataObj.get('email') || '').toString().trim();
        const name = /** @type {string} */ (formDataObj.get('name') || '').toString().trim();
        const password = /** @type {string} */ (formDataObj.get('password') || '').toString();
        const role = /** @type {string} */ (formDataObj.get('role') || 'user').toString();
        const organizationId = formDataObj.get('organization_id');
        
        // Basic form validation
        if (!email || !name || !password) {
            createUserError = localeLoaded ? $_('admin.users.errors.fillRequired', { default: 'Please fill in all required fields.' }) : 'Please fill in all required fields.';
            return;
        }
        
        if (!email.includes('@')) {
            createUserError = localeLoaded ? $_('admin.users.errors.invalidEmail', { default: 'Please enter a valid email address.' }) : 'Please enter a valid email address.';
            return;
        }
        
        createUserError = null;
        isCreatingUser = true;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error(localeLoaded ? $_('admin.users.errors.authTokenNotFound', { default: 'Authentication token not found. Please log in again.' }) : 'Authentication token not found. Please log in again.');
            }
            
            // Construct form data in URL-encoded format
            const formData = new URLSearchParams();
            formData.append('email', email);
            formData.append('name', name);
            formData.append('password', password);
            formData.append('role', role);
            
            // Add organization_id if selected
            if (organizationId && organizationId !== 'null' && organizationId !== '') {
                formData.append('organization_id', String(organizationId));
            }
            
            const apiUrl = getApiUrl('/admin/users/create');
            console.log(`Creating user at: ${apiUrl}`);
            
            const response = await axios.post(apiUrl, formData, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/x-www-form-urlencoded'
                }
            });
            
            console.log('Create user response:', response.data);
            
            if (response.data && response.data.success) {
                createUserSuccess = true;
                // Wait 1.5 seconds to show success message, then close modal and refresh list
                setTimeout(() => {
                    closeCreateUserModal();
                    fetchUsers(); // Refresh the users list
                }, 1500);
            } else {
                throw new Error(response.data.error || (localeLoaded ? $_('admin.users.errors.createFailed', { default: 'Failed to create user.' }) : 'Failed to create user.'));
            }
        } catch (err) {
            console.error('Error creating user:', err);
            if (axios.isAxiosError(err) && err.response?.data?.error) {
                createUserError = err.response.data.error;
            } else if (axios.isAxiosError(err) && err.response?.data?.detail) {
                // Handle validation errors from FastAPI
                if (Array.isArray(err.response.data.detail)) {
                    /** @type {Array<{msg: string}>} */
                    const details = err.response.data.detail;
                    createUserError = details.map(d => d.msg).join(', ');
                } else {
                    createUserError = err.response.data.detail;
                }
            } else if (err instanceof Error) {
                createUserError = err.message;
            } else {
                createUserError = localeLoaded ? $_('admin.users.errors.unknownError', { default: 'An unknown error occurred while creating the user.' }) : 'An unknown error occurred while creating the user.';
            }
        } finally {
            isCreatingUser = false;
        }
    }

    /**
     * Handle password change form submission
     * @param {Event} e - The form submission event
     */
    async function handleChangePassword(e) {
        e.preventDefault();
        
        // Basic form validation
        if (!passwordChangeData.new_password) {
            changePasswordError = localeLoaded ? $_('admin.users.errors.passwordRequired', { default: 'Please enter a new password.' }) : 'Please enter a new password.';
            return;
        }
        
        if (passwordChangeData.new_password.length < 8) {
            changePasswordError = localeLoaded ? $_('admin.users.errors.passwordMinLength', { default: 'Password should be at least 8 characters.' }) : 'Password should be at least 8 characters.';
            return;
        }
        
        changePasswordError = null;
        isChangingPassword = true;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error(localeLoaded ? $_('admin.users.errors.authTokenNotFound', { default: 'Authentication token not found. Please log in again.' }) : 'Authentication token not found. Please log in again.');
            }
            
            // Construct form data in URL-encoded format
            const formData = new URLSearchParams();
            formData.append('email', passwordChangeData.email);
            formData.append('new_password', passwordChangeData.new_password);
            
            const apiUrl = getApiUrl('/admin/users/update-password');
            console.log(`Changing password at: ${apiUrl}`);
            
            const response = await axios.post(apiUrl, formData, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/x-www-form-urlencoded'
                }
            });
            
            console.log('Change password response:', response.data);
            
            if (response.data && response.data.success) {
                changePasswordSuccess = true;
                // Wait 1.5 seconds to show success message, then close modal
                setTimeout(() => {
                    closeChangePasswordModal();
                }, 1500);
            } else {
                throw new Error(response.data.error || response.data.message || (localeLoaded ? $_('admin.users.errors.passwordChangeFailed', { default: 'Failed to change password.' }) : 'Failed to change password.'));
            }
        } catch (err) {
            console.error('Error changing password:', err);
            if (axios.isAxiosError(err) && err.response?.data?.error) {
                changePasswordError = err.response.data.error;
            } else if (axios.isAxiosError(err) && err.response?.data?.detail) {
                // Handle validation errors from FastAPI
                if (Array.isArray(err.response.data.detail)) {
                    /** @type {Array<{msg: string}>} */
                    const details = err.response.data.detail;
                    changePasswordError = details.map(d => d.msg).join(', ');
                } else {
                    changePasswordError = err.response.data.detail;
                }
            } else if (err instanceof Error) {
                changePasswordError = err.message;
            } else {
                changePasswordError = localeLoaded ? $_('admin.users.errors.passwordChangeUnknownError', { default: 'An unknown error occurred while changing the password.' }) : 'An unknown error occurred while changing the password.';
            }
        } finally {
            isChangingPassword = false;
        }
    }

    // --- Keyboard Event Handlers ---
    function handleKeydown(event) {
        // Handle ESC key to close modals
        if (event.key === 'Escape') {
            if (quotaEditAssistant) {
                closeQuotaEditModal();
            } else if (isCreateOrgModalOpen) {
                closeCreateOrgModal();
            } else if (isViewConfigModalOpen) {
                closeViewConfigModal();
            } else if (isChangePasswordModalOpen) {
                closeChangePasswordModal();
            }
        }
    }

    // --- Lifecycle ---
    onMount(() => {
        console.log("Admin page mounted");
        
        // Add global keydown listener for ESC key
        document.addEventListener('keydown', handleKeydown);
        
        // Check if user is logged in and is admin
        unsubscribeUser = user.subscribe(userData => {
            currentUserData = userData; // Store current user data for self-disable prevention
            
            if (userData.isLoggedIn) {
                // Gate the admin UI on the admin role (#416). The backend
                // authorizes the data, but the page must not render for
                // non-admins (client-side defense in depth).
                const userRole = userData.data?.role;
                if (userRole !== 'admin') {
                    console.warn("User lacks admin role, redirecting:", userRole);
                    goto(`${base}/`);
                }
            } else {
                console.warn("User not logged in, redirecting to login");
                goto(`${base}/`);
            }
        });

        unsubscribePage = page.subscribe(currentPage => {
            const viewParam = currentPage.url.searchParams.get('view');
            
            if (viewParam !== 'users') cancelUserRequest();
            if (viewParam === 'users') {
                console.log("URL indicates 'users' view.");
                currentView = 'users';
                fetchUsers(); // Always fetch when the view is users
                fetchOrganizationsForUsers(); // Fetch organizations for filter dropdown
            } else if (viewParam === 'organizations') {
                console.log("URL indicates 'organizations' view.");
                currentView = 'organizations';
                fetchOrganizations(); // Always fetch when the view is organizations
            } else if (viewParam === 'lti-settings') {
                console.log("URL indicates 'lti-settings' view.");
                currentView = 'lti-settings';
            } else if (viewParam === 'cost-management') {
                console.log("URL indicates 'cost-management' view.");
                currentView = 'cost-management';
                fetchCostData();
            } else if (viewParam === 'user-detail') {
                const idParam = currentPage.url.searchParams.get('id');
                if (idParam) {
                    console.log("URL indicates 'user-detail' view for user:", idParam);
                    const userId = parseInt(idParam, 10);
                    if (!isNaN(userId)) {
                        currentView = 'user-detail';
                        userDetailId = userId;
                        fetchUserDetail(userId);
                    } else {
                        currentView = 'users';
                        fetchUsers();
                    }
                } else {
                    currentView = 'users';
                    fetchUsers();
                }
            } else {
                console.log("URL indicates 'dashboard' view.");
                currentView = 'dashboard';
                fetchSystemStats(); // Fetch system stats for dashboard
            }
        });

    });

    onDestroy(() => {
        cancelUserRequest();
        
        // Remove global keydown listener (only on client)
        if (browser) {
            document.removeEventListener('keydown', handleKeydown);
        }
        
        if (unsubscribePage) {
            unsubscribePage();
        }
        if (unsubscribeUser) {
            unsubscribeUser();
        }
    });

    // --- Data Fetching ---
    // Get auth token from user store
    function getAuthToken() {
        const userData = $user;
        if (!userData.isLoggedIn || !userData.token) {
            console.error("No authentication token available. User must be logged in.");
            return null;
        }
        return userData.token;
    }

    // Fetch system-wide statistics for dashboard
    async function fetchSystemStats() {
        if (isLoadingStats) {
            console.log("Already loading stats, skipping duplicate request");
            return;
        }
        
        console.log("Fetching system statistics...");
        isLoadingStats = true;
        statsError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            const apiUrl = getApiUrl('/admin/system-stats');
            console.log(`Fetching stats from: ${apiUrl}`);

            const response = await axios.get(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            console.log('System Stats Response:', response.data);
            systemStats = response.data;
        } catch (err) {
            console.error('Error fetching system stats:', err);
            if (axios.isAxiosError(err) && err.response?.status === 401) {
                statsError = 'Access denied. Admin privileges required.';
            } else if (axios.isAxiosError(err) && err.response?.status === 403) {
                statsError = 'Admin privileges required to view system statistics.';
            } else if (axios.isAxiosError(err) && err.response?.data?.detail) {
                statsError = err.response.data.detail;
            } else if (err instanceof Error) {
                statsError = err.message;
            } else {
                statsError = 'An unknown error occurred while fetching statistics.';
            }
            systemStats = null;
        } finally {
            isLoadingStats = false;
        }
    }

    /** @type {AbortController | null} */
    let usersController = null;
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let usersTimer;

    function cancelUserRequest() {
        clearTimeout(usersTimer);
        usersController?.abort();
        usersController = null;
        isLoadingUsers = false;
    }

    async function fetchUsers() {
        cancelUserRequest();
        const controller = new AbortController();
        usersController = controller;
        isLoadingUsers = true;
        usersError = null;
        displayUsers = [];
        try {
            const token = getAuthToken();
            if (!token) throw new Error('Authentication token not found. Please log in again.');
            const result = await adminService.getUsers(token, {
                page: usersPage, limit: usersPerPage, sortBy: usersSortBy, order: usersSortOrder,
                type: usersFilterType, enabled: usersFilterEnabled, organization: usersFilterOrg,
                search: usersSearch
            }, controller.signal);
            if (controller.signal.aborted) return;
            if (!result.success) throw new Error(result.error || 'Failed to fetch users.');
            usersTotalItems = result.pagination.total;
            usersTotalPages = Math.max(1, result.pagination.total_pages);
            usersTotalCount = result.unfiltered_total;
            // A deletion or a status change can remove the last page.
            if (usersPage > usersTotalPages) {
                usersPage = usersTotalPages;
                await fetchUsers();
                return;
            }
            displayUsers = result.data.map((/** @type {any} */ u) => ({...u, selected: false}));
        } catch (err) {
            if (!controller.signal.aborted) {
                usersError = err instanceof Error ? err.message : 'Failed to fetch users.';
            }
        } finally {
            if (usersController === controller) {
                isLoadingUsers = false;
                usersController = null;
            }
        }
    }

    // Users filter/sort/pagination event handlers
    /** @param {CustomEvent<{value:string}>} event */
    function handleUsersSearchChange(event) {
        usersSearch = event.detail.value;
        usersPage = 1;
        cancelUserRequest();
        displayUsers = [];
        isLoadingUsers = true;
        usersTimer = setTimeout(fetchUsers, 300);
    }

    /** @param {CustomEvent<{key:string, value:string}>} event */
    function handleUsersFilterChange(event) {
        const { key, value } = event.detail;
        if (key === 'user_type') usersFilterType = value;
        else if (key === 'enabled') usersFilterEnabled = value;
        else if (key === 'organization') usersFilterOrg = value;
        usersPage = 1;
        void fetchUsers();
    }
    
    /** @param {string} column */
    function handleColumnSort(column) {
        if (usersSortBy === column) {
            // Toggle order if clicking same column
            usersSortOrder = usersSortOrder === 'asc' ? 'desc' : 'asc';
        } else {
            // New column, default to ascending
            usersSortBy = column;
            usersSortOrder = 'asc';
        }
        usersPage = 1;
        void fetchUsers();
    }

    /** @param {CustomEvent<{page:number}>} event */
    function handleUsersPageChange(event) {
        usersPage = event.detail.page;
        void fetchUsers();
    }
    
    /** @param {CustomEvent<{itemsPerPage:number}>} event */
    function handleUsersPerPageChange(event) {
        usersPerPage = event.detail.itemsPerPage;
        usersPage = 1;
        void fetchUsers();
    }
    
    function handleUsersClearFilters() {
        usersSearch = '';
        usersFilterType = '';
        usersFilterEnabled = '';
        usersFilterOrg = '';
        usersSortBy = 'id';
        usersSortOrder = 'asc';
        usersPage = 1;
        void fetchUsers();
    }

    async function fetchOrganizations() {
        if (isLoadingOrganizations) {
            return false;
        }
        
        isLoadingOrganizations = true;
        organizationsError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            const apiUrl = getApiUrl('/admin/organizations');

            const response = await axios.get(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            if (response.data && Array.isArray(response.data)) {
                organizations = response.data;
                return true;
            } else {
                throw new Error('Invalid response format.');
            }
        } catch (err) {
            if (axios.isAxiosError(err) && err.response?.status === 401) {
                organizationsError = 'Access denied. Admin privileges required.';
            } else if (axios.isAxiosError(err) && err.response?.data?.detail) {
                organizationsError = err.response.data.detail;
            } else if (err instanceof Error) {
                organizationsError = err.message;
            } else {
                organizationsError = 'An unknown error occurred while fetching organizations.';
            }
            return false;
        } finally {
            isLoadingOrganizations = false;
        }
    }

    async function fetchOrganizationsForUsers() {
        if (isLoadingOrganizationsForUsers) {
            console.log("Already loading organizations for users, skipping duplicate request");
            return;
        }
        
        console.log("Fetching organizations for user creation...");
        isLoadingOrganizationsForUsers = true;
        organizationsForUsersError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            const apiUrl = getApiUrl('/admin/organizations/list');
            console.log(`Fetching organizations for users from: ${apiUrl}`);

            const response = await axios.get(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            console.log('Organizations for Users API Response:', response.data);

            if (response.data && response.data.success && Array.isArray(response.data.data)) {
                organizationsForUsers = response.data.data;
                console.log(`Fetched ${organizationsForUsers.length} organizations for user assignment`);
            } else {
                throw new Error('Invalid response format.');
            }
        } catch (err) {
            console.error('Error fetching organizations for users:', err);
            if (axios.isAxiosError(err) && err.response?.status === 401) {
                organizationsForUsersError = 'Access denied. Admin privileges required.';
            } else if (axios.isAxiosError(err) && err.response?.data?.detail) {
                organizationsForUsersError = err.response.data.detail;
            } else if (err instanceof Error) {
                organizationsForUsersError = err.message;
            } else {
                organizationsForUsersError = 'An unknown error occurred while fetching organizations.';
            }
            organizationsForUsers = [];
        } finally {
            isLoadingOrganizationsForUsers = false;
        }
    }

    /**
     * @param {string} slug - Organization slug
     */
    async function fetchOrganizationConfig(slug) {
        if (!slug) return;
        
        isLoadingOrgConfig = true;
        configError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            const apiUrl = getApiUrl(`/admin/organizations/${slug}/config`);
            console.log(`Fetching organization config from: ${apiUrl}`);

            const response = await axios.get(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            console.log('Organization config response:', response.data);
            selectedOrgConfig = response.data;
        } catch (err) {
            console.error('Error fetching organization config:', err);
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                configError = err.response.data.detail;
            } else if (err instanceof Error) {
                configError = err.message;
            } else {
                configError = 'An unknown error occurred while fetching configuration.';
            }
        } finally {
            isLoadingOrgConfig = false;
        }
    }

    async function syncSystemOrganization() {
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            const apiUrl = getApiUrl('/admin/organizations/system/sync');
            console.log(`Syncing system organization at: ${apiUrl}`);

            const response = await axios.post(apiUrl, {}, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            console.log('Sync system organization response:', response.data);
            
            // Refresh organizations list
            fetchOrganizations();
            
            // Show success message
            showNotification('success', 'Sync Complete', 'System organization synced successfully!');
        } catch (err) {
            console.error('Error syncing system organization:', err);
            let errorMessage = 'Failed to sync system organization.';
            
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                errorMessage = err.response.data.detail;
            } else if (err instanceof Error) {
                errorMessage = err.message;
            }
            
            showNotification('error', 'Error', errorMessage);
        }
    }

    /**
     * Open delete organization confirmation modal
     * @param {string} slug - Organization slug
     */
    function deleteOrganization(slug) {
        orgToDelete = slug;
        showDeleteOrgModal = true;
    }
    
    /**
     * Confirm organization deletion
     */
    async function confirmDeleteOrganization() {
        if (!orgToDelete || isDeletingOrg) return;
        isDeletingOrg = true;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error('Authentication token not found. Please log in again.');
            }

            const apiUrl = getApiUrl(`/admin/organizations/${orgToDelete}`);
            console.log(`Deleting organization at: ${apiUrl}`);

            const response = await axios.delete(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            console.log('Delete organization response:', response.data);
            
            // Refresh organizations list
            fetchOrganizations();
            
            // Close modal and reset state
            showDeleteOrgModal = false;
            orgToDelete = null;
            
            // Show success message
            showNotification('success', 'Organization Deleted', 'Organization deleted successfully!');
        } catch (err) {
            console.error('Error deleting organization:', err);
            let errorMessage = 'Failed to delete organization.';
            
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                errorMessage = err.response.data.detail;
            } else if (err instanceof Error) {
                errorMessage = err.message;
            }
            
            showNotification('error', 'Error', errorMessage);
        } finally {
            isDeletingOrg = false;
        }
    }
    
    /**
     * Cancel organization deletion
     */
    function cancelDeleteOrganization() {
        if (isDeletingOrg) return;
        showDeleteOrgModal = false;
        orgToDelete = null;
    }

    /** @type {import('$lib/components/admin/migration/migration').School | null} */
    let migrationSourceOrg = $state(null);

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

<div class="container mx-auto px-4 py-8">
    <!-- Admin Navigation Tabs -->
    <div class="border-b border-gray-200 mb-6">
        <ul class="flex flex-wrap -mb-px">
            <li class="mr-2">
                <button
                    class={`inline-block py-2 px-4 text-sm font-medium ${currentView === 'dashboard' ? 'text-white bg-brand border-brand' : 'text-gray-500 hover:text-brand border-transparent'} rounded-t-lg border-b-2`}
                    onclick={showDashboard}
                    aria-label={localeLoaded ? $_('admin.tabs.dashboard', { default: 'Dashboard' }) : 'Dashboard'}
                >
                    {localeLoaded ? $_('admin.tabs.dashboard', { default: 'Dashboard' }) : 'Dashboard'}
                </button>
            </li>
            <li class="mr-2">
                <button
                    class={`inline-block py-2 px-4 text-sm font-medium ${currentView === 'users' ? 'text-white bg-brand border-brand' : 'text-gray-500 hover:text-brand border-transparent'} rounded-t-lg border-b-2`}
                    onclick={showUsers}
                    aria-label={localeLoaded ? $_('admin.tabs.users', { default: 'Users' }) : 'Users'}
                >
                    {localeLoaded ? $_('admin.tabs.users', { default: 'Users' }) : 'Users'}
                </button>
            </li>
            <li class="mr-2">
                <button
                    class={`inline-block py-2 px-4 text-sm font-medium ${currentView === 'organizations' ? 'text-white bg-brand border-brand' : 'text-gray-500 hover:text-brand border-transparent'} rounded-t-lg border-b-2`}
                    onclick={showOrganizations}
                    aria-label={localeLoaded ? $_('admin.tabs.organizations', { default: 'Organizations' }) : 'Organizations'}
                >
                    {localeLoaded ? $_('admin.tabs.organizations', { default: 'Organizations' }) : 'Organizations'}
                </button>
            </li>
            <li class="mr-2">
                <button
                    class={`inline-block py-2 px-4 text-sm font-medium ${currentView === 'lti-settings' ? 'text-white bg-brand border-brand' : 'text-gray-500 hover:text-brand border-transparent'} rounded-t-lg border-b-2`}
                    onclick={showLtiSettings}
                    aria-label={toolText('tab', "LTI Settings")}
                >
                    {toolText('tab', "LTI Settings")}
                </button>
            </li>
            <li class="mr-2">
                <button
                    class={`inline-block py-2 px-4 text-sm font-medium ${currentView === 'cost-management' ? 'text-white bg-brand border-brand' : 'text-gray-500 hover:text-brand border-transparent'} rounded-t-lg border-b-2`}
                    onclick={showCostManagement}
                    aria-label={localeLoaded ? $_('admin.tabs.costManagement', { default: 'Cost Management' }) : 'Cost Management'}
                >
                    {localeLoaded ? $_('admin.tabs.costManagement', { default: 'Cost Management' }) : 'Cost Management'}
                </button>
            </li>
        </ul>
    </div>

    <!-- View Content -->
    {#if currentView === 'dashboard'}
        <ServiceLog site />
        <AdminDashboard
            {systemStats}
            isLoading={isLoadingStats}
            error={statsError}
            {localeLoaded}
            onRefresh={fetchSystemStats}
            onShowUsers={showUsers}
            onShowOrganizations={showOrganizations}
        />
    {:else if currentView === 'users'}
        <!-- Users Management View -->
        <div class="flex justify-between items-center mb-6">
            <h1 class="text-2xl font-semibold text-gray-800">{localeLoaded ? $_('admin.users.title', { default: 'User Management' }) : 'User Management'}</h1>
            <button
                onclick={openCreateUserModal}
                class="bg-brand text-white py-2 px-4 rounded hover:bg-brand-hover focus:outline-none focus:ring-2 focus:ring-brand focus:ring-opacity-50"
                aria-label={localeLoaded ? $_('admin.users.actions.create', { default: 'Create User' }) : 'Create User'}
            >
                {localeLoaded ? $_('admin.users.actions.create', { default: 'Create User' }) : 'Create User'}
            </button>
        </div>

        <!-- Filter Bar -->
        <FilterBar
            searchPlaceholder={localeLoaded ? $_('admin.users.searchPlaceholder', { default: 'Search users by name, email, organization...' }) : 'Search users by name, email, organization...'}
            searchValue={usersSearch}
            filters={[
                {
                    key: 'user_type',
                    label: localeLoaded ? $_('admin.users.filters.type', { default: 'User Type' }) : 'User Type',
                    options: [
                        { value: 'admin', label: localeLoaded ? $_('admin.users.filtersOptions.admin', { default: 'Admin' }) : 'Admin' },
                        { value: 'creator', label: localeLoaded ? $_('admin.users.filtersOptions.creator', { default: 'Creator' }) : 'Creator' },
                        { value: 'lti_creator', label: localeLoaded ? $_('admin.users.filtersOptions.ltiCreator', { default: 'LTI Creator' }) : 'LTI Creator' },
                    ]
                },
                {
                    key: 'enabled',
                    label: localeLoaded ? $_('admin.users.filters.status', { default: 'Status' }) : 'Status',
                    options: [
                        { value: 'true', label: localeLoaded ? $_('admin.users.filtersOptions.active', { default: 'Active' }) : 'Active' },
                        { value: 'false', label: localeLoaded ? $_('admin.users.filtersOptions.disabled', { default: 'Disabled' }) : 'Disabled' }
                    ]
                },
                ...(organizationsForUsers.length > 0 ? [{
                    key: 'organization',
                    label: localeLoaded ? $_('admin.users.table.organization', { default: 'Organization' }) : 'Organization',
                    options: organizationsForUsers.map(org => ({
                        value: String(org.id),
                        label: org.name
                    }))
                }] : [])
            ]}
            filterValues={{
                user_type: usersFilterType,
                enabled: usersFilterEnabled,
                organization: usersFilterOrg
            }}
            showSort={false}
            on:searchChange={handleUsersSearchChange}
            on:filterChange={handleUsersFilterChange}
            on:clearFilters={handleUsersClearFilters}
        />

        {#if isLoadingUsers}
            <p class="text-center text-gray-500 py-4">{localeLoaded ? $_('admin.users.loading', { default: 'Loading users...' }) : 'Loading users...'}</p>
        {:else if usersError}
            <div class="bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative mb-6" role="alert">
                <strong class="font-bold">{localeLoaded ? $_('admin.users.errorTitle', { default: 'Error:' }) : 'Error:'}</strong>
                <span class="block sm:inline"> {usersError}</span>
            </div>
            <!-- Button to retry fetching -->
            <div class="text-center">
                <button
                    onclick={fetchUsers}
                    class="bg-brand text-white py-2 px-4 rounded hover:bg-brand-hover focus:outline-none focus:ring-2 focus:ring-brand focus:ring-opacity-50"
                >
                    {localeLoaded ? $_('admin.users.retry', { default: 'Retry' }) : 'Retry'}
                </button>
            </div>
        {:else}
            <!-- Results count -->
            <div class="flex justify-between items-center mb-4 px-4">
                <div class="text-sm text-gray-600">
                    {#if usersSearch || usersFilterType || usersFilterEnabled || usersFilterOrg}
                        {localeLoaded ? $_('admin.users.resultsCount.showing', { default: 'Showing {filtered} of {total} users', values: { filtered: usersTotalItems, total: usersTotalCount } }) : `Showing ${usersTotalItems} of ${usersTotalCount} users`}
                    {:else}
                        {localeLoaded ? $_('admin.users.resultsCount.total', { default: '{count} users', values: { count: usersTotalItems } }) : `${usersTotalItems} users`}
                    {/if}
                </div>
            </div>

            {#if displayUsers.length === 0}
                {#if usersTotalCount === 0}
                    <!-- No users at all -->
                    <div class="text-center py-12 bg-white border border-gray-200 rounded-lg">
                        <p class="text-gray-500">{localeLoaded ? $_('admin.users.noUsers', { default: 'No users found.' }) : 'No users found.'}</p>
                    </div>
                {:else}
                    <!-- No results match filters -->
                    <div class="text-center py-12 bg-white border border-gray-200 rounded-lg">
                        <p class="text-gray-500 mb-4">{localeLoaded ? $_('admin.users.resultsCount.noMatch', { default: 'No users match your filters' }) : 'No users match your filters'}</p>
                        <button 
                            onclick={handleUsersClearFilters}
                            class="text-brand hover:text-brand-hover hover:underline focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-brand rounded-md px-3 py-1"
                        >
                            {localeLoaded ? $_('admin.users.resultsCount.clearFilters', { default: 'Clear filters' }) : 'Clear filters'}
                        </button>
                    </div>
                {/if}
            {:else}
            <!-- Bulk Actions Toolbar -->
            {#if selectedUsers.length > 0}
                <div class="bg-blue-50 border border-blue-200 rounded-lg p-4 mb-4 shadow-sm">
                    <div class="flex items-center justify-between">
                        <span class="text-sm font-medium text-gray-700">
                            {selectedUsers.length === 1 
                                ? (localeLoaded ? $_('admin.users.bulkActions.selected', { default: '{count} user selected', values: { count: selectedUsers.length } }) : `${selectedUsers.length} user selected`)
                                : (localeLoaded ? $_('admin.users.bulkActions.selectedPlural', { default: '{count} users selected', values: { count: selectedUsers.length } }) : `${selectedUsers.length} users selected`)
                            }
                        </span>
                        <div class="flex gap-2">
                            <button 
                                class="bg-amber-600 hover:bg-amber-700 text-white py-2 px-4 rounded text-sm font-medium transition-colors"
                                onclick={handleBulkDisable}
                            >
                                {localeLoaded ? $_('admin.users.bulkActions.disableSelected', { default: 'Disable Selected' }) : 'Disable Selected'}
                            </button>
                            <button 
                                class="bg-green-600 hover:bg-green-700 text-white py-2 px-4 rounded text-sm font-medium transition-colors"
                                onclick={handleBulkEnable}
                            >
                                {localeLoaded ? $_('admin.users.bulkActions.enableSelected', { default: 'Enable Selected' }) : 'Enable Selected'}
                            </button>
                            <button 
                                class="bg-gray-500 hover:bg-gray-600 text-white py-2 px-4 rounded text-sm font-medium transition-colors"
                                onclick={clearSelection}
                            >
                                {localeLoaded ? $_('admin.users.bulkActions.clear', { default: 'Clear' }) : 'Clear'}
                            </button>
                        </div>
                    </div>
                </div>
            {/if}

            <!-- Responsive Table Wrapper -->
            <div class="overflow-x-auto shadow-md sm:rounded-lg mb-6 border border-gray-200">
                <table class="min-w-full divide-y divide-gray-200">
                    <thead class="bg-gray-50">
                        <tr>
                            <th scope="col" class="px-6 py-3 text-left">
                                <input 
                                    type="checkbox" 
                                    checked={selectedUsers.length > 0 && selectedUsers.length === users.filter(u => !(currentUserData && currentUserData.email === u.email)).length}
                                    onchange={handleSelectAll}
                                    class="w-5 h-5 text-blue-600 bg-white border-2 border-gray-400 rounded cursor-pointer focus:ring-2 focus:ring-blue-500 checked:bg-blue-600 checked:border-blue-600"
                                    style="accent-color: #2563eb;"
                                    aria-label="Select all users"
                                />
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                <div class="flex flex-col gap-1">
                                    <button 
                                        onclick={() => handleColumnSort('name')}
                                        class="flex items-center gap-1 hover:text-brand-hover focus:outline-none group"
                                    >
                                        {localeLoaded ? $_('admin.users.table.name', { default: 'Name' }) : 'Name'}
                                        <span class="inline-flex flex-col {usersSortBy === 'name' ? 'text-brand' : 'text-gray-400 group-hover:text-gray-600'}">
                                            {#if usersSortBy === 'name'}
                                                {#if usersSortOrder === 'asc'}
                                                    <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20"><path d="M5.293 9.707a1 1 0 010-1.414l4-4a1 1 0 011.414 0l4 4a1 1 0 01-1.414 1.414L10 6.414l-3.293 3.293a1 1 0 01-1.414 0z"/></svg>
                                                {:else}
                                                    <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20"><path d="M14.707 10.293a1 1 0 010 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 111.414-1.414L10 13.586l3.293-3.293a1 1 0 011.414 0z"/></svg>
                                                {/if}
                                            {:else}
                                                <svg class="w-4 h-4 opacity-0 group-hover:opacity-50" fill="currentColor" viewBox="0 0 20 20"><path d="M5.293 9.707a1 1 0 010-1.414l4-4a1 1 0 011.414 0l4 4a1 1 0 01-1.414 1.414L10 6.414l-3.293 3.293a1 1 0 01-1.414 0z"/></svg>
                                            {/if}
                                        </span>
                                    </button>
                                    <button 
                                        onclick={() => handleColumnSort('email')}
                                        class="flex items-center gap-1 hover:text-brand-hover focus:outline-none group text-gray-400"
                                    >
                                        {localeLoaded ? $_('admin.users.table.email', { default: 'Email' }) : 'Email'}
                                        <span class="inline-flex flex-col {usersSortBy === 'email' ? 'text-brand' : 'text-gray-400 group-hover:text-gray-600'}">
                                            {#if usersSortBy === 'email'}
                                                {#if usersSortOrder === 'asc'}
                                                    <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20"><path d="M5.293 9.707a1 1 0 010-1.414l4-4a1 1 0 011.414 0l4 4a1 1 0 01-1.414 1.414L10 6.414l-3.293 3.293a1 1 0 01-1.414 0z"/></svg>
                                                {:else}
                                                    <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20"><path d="M14.707 10.293a1 1 0 010 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 111.414-1.414L10 13.586l3.293-3.293a1 1 0 011.414 0z"/></svg>
                                                {/if}
                                            {:else}
                                                <svg class="w-4 h-4 opacity-0 group-hover:opacity-50" fill="currentColor" viewBox="0 0 20 20"><path d="M5.293 9.707a1 1 0 010-1.414l4-4a1 1 0 011.414 0l4 4a1 1 0 01-1.414 1.414L10 6.414l-3.293 3.293a1 1 0 01-1.414 0z"/></svg>
                                            {/if}
                                        </span>
                                    </button>
                                </div>
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider hidden md:table-cell">
                                <div class="flex flex-col">
                                    <span>{localeLoaded ? $_('admin.users.table.userType', { default: 'User Type' }) : 'User Type'}</span>
                                    <span class="text-gray-400">{localeLoaded ? $_('admin.users.table.status', { default: 'Status' }) : 'Status'}</span>
                                </div>
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider hidden md:table-cell">
                                <button 
                                    onclick={() => handleColumnSort('organization.name')}
                                    class="flex items-center gap-1 hover:text-brand-hover focus:outline-none group"
                                >
                                    {localeLoaded ? $_('admin.users.table.organization', { default: 'Organization' }) : 'Organization'}
                                    <span class="inline-flex flex-col {usersSortBy === 'organization.name' ? 'text-brand' : 'text-gray-400 group-hover:text-gray-600'}">
                                        {#if usersSortBy === 'organization.name'}
                                            {#if usersSortOrder === 'asc'}
                                                <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20"><path d="M5.293 9.707a1 1 0 010-1.414l4-4a1 1 0 011.414 0l4 4a1 1 0 01-1.414 1.414L10 6.414l-3.293 3.293a1 1 0 01-1.414 0z"/></svg>
                                            {:else}
                                                <svg class="w-4 h-4" fill="currentColor" viewBox="0 0 20 20"><path d="M14.707 10.293a1 1 0 010 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 111.414-1.414L10 13.586l3.293-3.293a1 1 0 011.414 0z"/></svg>
                                            {/if}
                                        {:else}
                                            <svg class="w-4 h-4 opacity-0 group-hover:opacity-50" fill="currentColor" viewBox="0 0 20 20"><path d="M5.293 9.707a1 1 0 010-1.414l4-4a1 1 0 011.414 0l4 4a1 1 0 01-1.414 1.414L10 6.414l-3.293 3.293a1 1 0 01-1.414 0z"/></svg>
                                        {/if}
                                    </span>
                                </button>
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                {localeLoaded ? $_('admin.users.table.actions', { default: 'Actions' }) : 'Actions'}
                            </th>
                        </tr>
                    </thead>
                    <tbody class="bg-white divide-y divide-gray-200">
                        {#each users as user (user.id)}
                            <tr class="hover:bg-gray-50" class:opacity-60={!user.enabled}>
                                <td class="px-6 py-4 whitespace-nowrap align-top">
                                    <input 
                                        type="checkbox" 
                                        bind:checked={user.selected}
                                        disabled={currentUserData && currentUserData.email === user.email}
                                        class="w-5 h-5 text-blue-600 bg-white border-2 border-gray-400 rounded cursor-pointer focus:ring-2 focus:ring-blue-500 disabled:opacity-50 disabled:cursor-not-allowed checked:bg-blue-600 checked:border-blue-600"
                                        style="accent-color: #2563eb;"
                                        aria-label={`Select ${user.name}`}
                                    />
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap align-top">
                                    <div class="text-sm font-medium">
                                        <button
                                            class="text-brand hover:text-brand/80 hover:underline font-medium text-left"
                                            onclick={() => showUserDetail(user.id)}
                                            title={localeLoaded ? $_('admin.users.viewProfile', { default: 'View user profile' }) : 'View user profile'}
                                        >
                                            {user.name || '-'}
                                        </button>
                                    </div>
                                    <div class="text-xs text-gray-500">{user.email}</div>
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap hidden md:table-cell" style="font-size: 0.8125rem;">
                                    <div>
                                        {#if user.role === 'admin'}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-red-100 text-red-800">
                                                {localeLoaded ? $_('admin.users.filtersOptions.admin', { default: 'Admin' }) : 'Admin'}
                                            </span>
                                        {:else if user.auth_provider === 'lti_creator'}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-blue-100 text-blue-800">
                                                {localeLoaded ? $_('admin.users.filtersOptions.ltiCreator', { default: 'LTI Creator' }) : 'LTI Creator'}
                                            </span>
                                        {:else if user.user_type === 'end_user'}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-purple-100 text-purple-800">
                                                {localeLoaded ? $_('admin.users.filtersOptions.endUser', { default: 'Retired account' }) : 'Retired account'}
                                            </span>
                                        {:else if user.organization_role === 'admin' || user.organization_role === 'owner'}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-orange-100 text-orange-800">
                                                {localeLoaded ? $_('admin.users.tableValues.orgAdmin', { default: 'Org Admin' }) : 'Org Admin'}
                                            </span>
                                        {:else}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-green-100 text-green-800">
                                                {localeLoaded ? $_('admin.users.filtersOptions.creator', { default: 'Creator' }) : 'Creator'}
                                            </span>
                                        {/if}
                                    </div>
                                    <div class="mt-1">
                                        <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full {user.enabled ? 'bg-green-100 text-green-800' : 'bg-red-100 text-red-800'}">
                                            {user.enabled 
                                                ? (localeLoaded ? $_('admin.users.filtersOptions.active', { default: 'Active' }) : 'Active')
                                                : (localeLoaded ? $_('admin.users.filtersOptions.disabled', { default: 'Disabled' }) : 'Disabled')
                                            }
                                        </span>
                                    </div>
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap text-sm text-gray-800 hidden md:table-cell">
                                    {#if user.organization}
                                        <div class="flex items-center flex-wrap gap-1">
                                            <span class="text-sm font-medium text-gray-900">{user.organization.name || '-'}</span>
                                            {#if user.organization.is_system}
                                                <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-yellow-100 text-yellow-800">
                                                    {localeLoaded ? $_('admin.users.tableValues.system', { default: 'System' }) : 'System'}
                                                </span>
                                            {/if}
                                        </div>
                                    {:else}
                                        <span class="text-gray-400">{localeLoaded ? $_('admin.users.tableValues.noOrganization', { default: 'No Organization' }) : 'No Organization'}</span>
                                    {/if}
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap text-xs font-medium">
                                    <div class="flex flex-col gap-1">
                                        <!-- Change Password (only for non-LTI users) -->
                                        {#if user.auth_provider !== 'lti_creator'}
                                            <button 
                                                class="inline-flex items-center gap-1 text-amber-600 hover:text-amber-800" 
                                                title={localeLoaded ? $_('admin.users.actions.changePassword', { default: 'Change Password' }) : 'Change Password'}
                                                aria-label={localeLoaded ? $_('admin.users.actions.changePassword', { default: 'Change Password' }) : 'Change Password'}
                                                onclick={() => openChangePasswordModal(user.email, user.name)}
                                            >
                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                  <path stroke-linecap="round" stroke-linejoin="round" d="M16.5 10.5V6.75a4.5 4.5 0 10-9 0v3.75m-.75 11.25h10.5a2.25 2.25 0 002.25-2.25v-6.75a2.25 2.25 0 00-2.25-2.25H6.75a2.25 2.25 0 00-2.25 2.25v6.75a2.25 2.25 0 002.25 2.25z" />
                                                </svg>
                                                {localeLoaded ? $_('admin.users.actions.changePassword', { default: 'Password' }) : 'Password'}
                                            </button>
                                        {/if}
                                        <!-- Act as this creator (#523) -->
                                        {#if !(currentUserData && currentUserData.email === user.email) && user.role !== 'admin'}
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
                                        {#if !(currentUserData && currentUserData.email === user.email)}
                                            {#if user.enabled}
                                                <button
                                                    class="inline-flex items-center gap-1 text-red-500 hover:text-red-700"
                                                    title={localeLoaded ? $_('admin.users.actions.disable', { default: 'Disable User' }) : 'Disable User'}
                                                    aria-label={localeLoaded ? $_('admin.users.actions.disable', { default: 'Disable User' }) : 'Disable User'}
                                                    onclick={() => toggleUserStatusAdmin(user)}
                                                >
                                                    <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                        <path stroke-linecap="round" stroke-linejoin="round" d="M22 10.5h-6m-2.25-4.125a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zM4 19.235v-.11a6.375 6.375 0 0112.75 0v.109A12.318 12.318 0 0110.374 21c-2.331 0-4.512-.645-6.374-1.766z" />
                                                    </svg>
                                                    {localeLoaded ? $_('admin.users.actions.disable', { default: 'Disable' }) : 'Disable'}
                                                </button>
                                            {:else}
                                                <button
                                                    class="inline-flex items-center gap-1 text-green-600 hover:text-green-800"
                                                    title={localeLoaded ? $_('admin.users.actions.enable', { default: 'Enable User' }) : 'Enable User'}
                                                    aria-label={localeLoaded ? $_('admin.users.actions.enable', { default: 'Enable User' }) : 'Enable User'}
                                                    onclick={() => toggleUserStatusAdmin(user)}
                                                >
                                                    <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                        <path stroke-linecap="round" stroke-linejoin="round" d="M18 7.5v3m0 0v3m0-3h3m-3 0h-3m-2.25-4.125a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zM4 19.235v-.11a6.375 6.375 0 0112.75 0v.109A12.318 12.318 0 0110.374 21c-2.331 0-4.512-.645-6.374-1.766z" />
                                                    </svg>
                                                    {localeLoaded ? $_('admin.users.actions.enable', { default: 'Enable' }) : 'Enable'}
                                                </button>
                                            {/if}
                                        {/if}
                                        <!-- Delete button - only shown for disabled users -->
                                        {#if !user.enabled && !(currentUserData && currentUserData.email === user.email)}
                                            <button
                                                class="inline-flex items-center gap-1 text-red-600 hover:text-red-900"
                                                title="Delete User"
                                                aria-label="Delete User"
                                                onclick={() => showDeleteDialog(user)}
                                            >
                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
                                                </svg>
                                                Delete
                                            </button>
                                        {/if}
                                    </div>
                                </td>
                            </tr>
                        {/each}
                    </tbody>
                </table>
            </div>
            
            <!-- Pagination -->
            <Pagination
                currentPage={usersPage}
                totalPages={usersTotalPages}
                totalItems={usersTotalItems}
                itemsPerPage={usersPerPage}
                itemsPerPageOptions={[10, 25, 50, 100]}
                on:pageChange={handleUsersPageChange}
                on:itemsPerPageChange={handleUsersPerPageChange}
            />
            {/if}
        {/if}
    {:else if currentView === 'organizations'}
        <!-- Organizations Management View -->
        <div class="flex justify-between items-center mb-6">
            <h1 class="text-2xl font-semibold text-gray-800">{localeLoaded ? $_('admin.organizations.title', { default: 'Organization Management' }) : 'Organization Management'}</h1>
            <div class="flex space-x-2">
                <button 
                    onclick={syncSystemOrganization}
                    class="bg-green-600 text-white py-2 px-4 rounded hover:bg-green-700 focus:outline-none focus:ring-2 focus:ring-green-600 focus:ring-opacity-50"
                    aria-label={localeLoaded ? $_('admin.organizations.actions.syncSystem', { default: 'Sync System Organization' }) : 'Sync System Organization'}
                >
                    {localeLoaded ? $_('admin.organizations.actions.syncSystem', { default: 'Sync System' }) : 'Sync System'}
                </button>
                <button
                    onclick={openCreateOrgModal}
                    class="bg-brand text-white py-2 px-4 rounded hover:bg-brand-hover focus:outline-none focus:ring-2 focus:ring-brand focus:ring-opacity-50"
                    aria-label={localeLoaded ? $_('admin.organizations.actions.create', { default: 'Create Organization' }) : 'Create Organization'}
                >
                    {localeLoaded ? $_('admin.organizations.actions.create', { default: 'Create Organization' }) : 'Create Organization'}
                </button>
            </div>
        </div>

        {#if isLoadingOrganizations}
            <p class="text-center text-gray-500 py-4">{localeLoaded ? $_('admin.organizations.loading', { default: 'Loading organizations...' }) : 'Loading organizations...'}</p>
        {:else if organizationsError}
            <div class="bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative mb-6" role="alert">
                <strong class="font-bold">{localeLoaded ? $_('admin.organizations.errorTitle', { default: 'Error:' }) : 'Error:'}</strong>
                <span class="block sm:inline"> {organizationsError}</span>
            </div>
            <!-- Button to retry fetching -->
            <div class="text-center">
                <button
                    onclick={fetchOrganizations}
                    class="bg-brand text-white py-2 px-4 rounded hover:bg-brand-hover focus:outline-none focus:ring-2 focus:ring-brand focus:ring-opacity-50"
                >
                    {localeLoaded ? $_('admin.organizations.retry', { default: 'Retry' }) : 'Retry'}
                </button>
            </div>
        {:else if organizations.length === 0}
            <p class="text-center text-gray-500 py-4">{localeLoaded ? $_('admin.organizations.noOrganizations', { default: 'No organizations found.' }) : 'No organizations found.'}</p>
        {:else}
            <!-- Responsive Table Wrapper -->
            <div class="overflow-x-auto shadow-md sm:rounded-lg mb-6 border border-gray-200">
                <table class="min-w-full divide-y divide-gray-200">
                    <thead class="bg-gray-50">
                        <tr>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                {localeLoaded ? $_('admin.organizations.table.name', { default: 'Name' }) : 'Name'}
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                {localeLoaded ? $_('admin.organizations.table.slug', { default: 'Slug' }) : 'Slug'}
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider hidden md:table-cell">
                                {localeLoaded ? $_('admin.organizations.table.status', { default: 'Status' }) : 'Status'}
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider hidden lg:table-cell">
                                {localeLoaded ? $_('admin.organizations.table.type', { default: 'Type' }) : 'Type'}
                            </th>
                            <th scope="col" class="px-6 py-3 text-left text-xs font-medium text-brand uppercase tracking-wider">
                                {localeLoaded ? $_('admin.organizations.table.actions', { default: 'Actions' }) : 'Actions'}
                            </th>
                        </tr>
                    </thead>
                    <tbody class="bg-white divide-y divide-gray-200">
                        {#each organizations as org (org.id)}
                            <tr class="hover:bg-gray-50">
                                <td class="px-6 py-4 whitespace-nowrap align-top">
                                    <button 
                                        class="text-sm font-medium text-blue-600 hover:text-blue-800 hover:underline cursor-pointer bg-transparent border-none p-0"
                                        onclick={() => administerOrganization(org)}
                                        title="Go to organization settings"
                                    >
                                        {org.name || '-'}
                                    </button>
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap align-top">
                                    <div class="text-sm text-gray-800 font-mono">{org.slug}</div>
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap text-sm text-gray-800 hidden md:table-cell">
                                    <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full {org.status === 'active' ? 'bg-green-100 text-green-800' : 'bg-yellow-100 text-yellow-800'}">
                                        {org.status}
                                    </span>
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap text-sm text-gray-800 hidden lg:table-cell">
                                    <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full {org.is_system ? 'bg-blue-100 text-blue-800' : 'bg-gray-100 text-gray-800'}">
                                        {org.is_system ? 'System' : 'Regular'}
                                    </span>
                                </td>
                                <td class="px-6 py-4 whitespace-nowrap text-sm font-medium">
                                    <div class="flex space-x-2">
                                        <button 
                                            class="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-white bg-green-600 hover:bg-green-700 rounded-md shadow-sm transition-colors" 
                                            title="Manage Organization"
                                            aria-label="Manage Organization"
                                            onclick={() => administerOrganization(org)}
                                        >
                                            <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                <path stroke-linecap="round" stroke-linejoin="round" d="M10.343 3.94c.09-.542.56-.94 1.11-.94h1.093c.55 0 1.02.398 1.11.94l.149.894c.07.424.384.764.78.93.398.164.855.142 1.205-.108l.737-.527a1.125 1.125 0 011.45.12l.773.774c.39.389.44 1.002.12 1.45l-.527.737c-.25.35-.272.806-.107 1.204.165.397.505.71.93.78l.893.15c.543.09.94.56.94 1.109v1.094c0 .55-.397 1.02-.94 1.11l-.893.149c-.425.07-.765.383-.93.78-.165.398-.143.854.107 1.204l.527.738c.32.447.269 1.06-.12 1.45l-.774.773a1.125 1.125 0 01-1.449.12l-.738-.527c-.35-.25-.806-.272-1.203-.107-.397.165-.71.505-.781.929l-.149.894c-.09.542-.56.94-1.11.94h-1.094c-.55 0-1.019-.398-1.11-.94l-.148-.894c-.071-.424-.384-.764-.781-.93-.398-.164-.854-.142-1.204.108l-.738.527c-.447.32-1.06.269-1.45-.12l-.773-.774a1.125 1.125 0 01-.12-1.45l.527-.737c.25-.35.273-.806.108-1.204-.165-.397-.505-.71-.93-.78l-.894-.15c-.542-.09-.94-.56-.94-1.109v-1.094c0-.55.398-1.02.94-1.11l.894-.149c.424-.07.765-.383.93-.78.165-.398.143-.854-.107-1.204l-.527-.738a1.125 1.125 0 01.12-1.45l.773-.773a1.125 1.125 0 011.45-.12l.737.527c.35.25.807.272 1.204.107.397-.165.71-.505.78-.929l.15-.894z" />
                                                <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                                            </svg>
                                            Manage
                                        </button>
                                        {#if !org.is_system}
                                            <button 
                                                class="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium text-white bg-indigo-600 hover:bg-indigo-700 rounded-md shadow-sm transition-colors" 
                                                title="Manage Members & Roles"
                                                aria-label="Manage Members & Roles"
                                                onclick={() => openMembersModal(org)}
                                            >
                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M15 19.128a9.38 9.38 0 002.625.372 9.337 9.337 0 004.121-.952 4.125 4.125 0 00-7.533-2.493M15 19.128v-.003c0-1.113-.285-2.16-.786-3.07M15 19.128v.106A12.318 12.318 0 018.624 21c-2.331 0-4.512-.645-6.374-1.766l-.001-.109a6.375 6.375 0 0111.964-3.07M12 6.375a3.375 3.375 0 11-6.75 0 3.375 3.375 0 016.75 0zm8.25 2.25a2.625 2.625 0 11-5.25 0 2.625 2.625 0 015.25 0z" />
                                                </svg>
                                                Members
                                            </button>
                                        {/if}
                                        <button 
                                            class="text-blue-600 hover:text-blue-800" 
                                            title={localeLoaded ? $_('admin.organizations.actions.viewConfig', { default: 'View Configuration' }) : 'View Configuration'}
                                            aria-label={localeLoaded ? $_('admin.organizations.actions.viewConfig', { default: 'View Configuration' }) : 'View Configuration'}
                                            onclick={() => openViewConfigModal(org)}
                                        >
                                            <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-5 h-5">
                                                <path stroke-linecap="round" stroke-linejoin="round" d="M2.036 12.322a1.012 1.012 0 010-.639C3.423 7.51 7.36 4.5 12 4.5c4.638 0 8.573 3.007 9.963 7.178.07.207.07.431 0 .639C20.577 16.49 16.64 19.5 12 19.5c-4.638 0-8.573-3.007-9.963-7.178z" />
                                                <path stroke-linecap="round" stroke-linejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                                            </svg>
                                        </button>
                                        {#if !org.is_system}
                                            <button 
                                                class="text-purple-600 hover:text-purple-800" 
                                                title={localeLoaded ? $_('admin.organizations.actions.migrate', { default: 'Migrate Organization' }) : 'Migrate Organization'}
                                                aria-label={localeLoaded ? $_('admin.organizations.actions.migrate', { default: 'Migrate Organization' }) : 'Migrate Organization'}
                                                onclick={() => migrationSourceOrg = org}
                                            >
                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-5 h-5">
                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M7.5 21L3 16.5m0 0L7.5 12M3 16.5h13.5m0-13.5L21 7.5m0 0L16.5 12M21 7.5H7.5" />
                                                </svg>
                                            </button>
                                            <button 
                                                class="text-red-600 hover:text-red-800" 
                                                title={localeLoaded ? $_('admin.organizations.actions.delete', { default: 'Delete Organization' }) : 'Delete Organization'}
                                                aria-label={localeLoaded ? $_('admin.organizations.actions.delete', { default: 'Delete Organization' }) : 'Delete Organization'}
                                                onclick={() => deleteOrganization(org.slug)}
                                            >
                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-5 h-5">
                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M14.74 9l-.346 9m-4.788 0L9.26 9m9.968-3.21c.342.052.682.107 1.022.166m-1.022-.165L18.16 19.673a2.25 2.25 0 01-2.244 2.077H8.084a2.25 2.25 0 01-2.244-2.077L4.772 5.79m14.456 0a48.108 48.108 0 00-3.478-.397m-12 .562c.34-.059.68-.114 1.022-.165m0 0a48.11 48.11 0 013.478-.397m7.5 0v-.916c0-1.18-.91-2.164-2.09-2.201a51.964 51.964 0 00-3.32 0c-1.18.037-2.09 1.022-2.09 2.201v.916m7.5 0a48.667 48.667 0 00-7.5 0" />
                                                </svg>
                                            </button>
                                        {/if}
                                    </div>
                                </td>
                            </tr>
                        {/each}
                    </tbody>
                </table>
            </div>
        {/if}
    {/if}
</div>

<!-- Change Password Modal (Shared Component) -->
<ChangePasswordModal
    isOpen={isChangePasswordModalOpen}
    userName={selectedUserName}
    userEmail={passwordChangeData.email}
    newPassword={passwordChangeData.new_password}
    isChanging={isChangingPassword}
    error={changePasswordError}
    success={changePasswordSuccess}
    {localeLoaded}
    onSubmit={handleChangePassword}
    onClose={closeChangePasswordModal}
    onPasswordChange={(pwd) => { passwordChangeData.new_password = pwd; }}
/>

<!-- Create User Modal (Shared Component) -->
<UserForm
    isOpen={isCreateUserModalOpen}
    isSuperAdmin={true}
    {newUser}
    organizations={organizationsForUsers}
    isLoadingOrganizations={isLoadingOrganizationsForUsers}
    organizationsError={organizationsForUsersError}
    isCreating={isCreatingUser}
    error={createUserError}
    success={createUserSuccess}
    {localeLoaded}
    onSubmit={handleCreateUser}
    onClose={closeCreateUserModal}
    onUserChange={(user) => { newUser = user; }}
/>

<!-- Create Organization Modal -->
<OrgForm
    bind:isOpen={isCreateOrgModalOpen}
    {localeLoaded}
    {getAuthToken}
    onSuccess={() => fetchOrganizations()}
    onClose={closeCreateOrgModal}
/>

<!-- View Configuration Modal -->
{#if isViewConfigModalOpen && selectedOrg}
    <div class="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50 flex items-center justify-center">
        <div class="relative mx-auto p-5 border w-full max-w-4xl shadow-lg rounded-md bg-white max-h-[90vh] overflow-y-auto">
            <div class="mt-3">
                <div class="flex justify-between items-center mb-4">
                    <h3 class="text-lg leading-6 font-medium text-gray-900">
                        Configuration: {selectedOrg.name} ({selectedOrg.slug})
                    </h3>
                    <button 
                        onclick={closeViewConfigModal}
                        class="text-gray-400 hover:text-gray-600"
                        aria-label="Close"
                    >
                        <svg class="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12"></path>
                        </svg>
                    </button>
                </div>

                {#if isLoadingOrgConfig}
                    <div class="text-center py-8">
                        <p class="text-gray-500">Loading configuration...</p>
                    </div>
                {:else if configError}
                    <div class="bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                        <strong class="font-bold">Error:</strong>
                        <span class="block sm:inline"> {configError}</span>
                    </div>
                {:else if selectedOrgConfig}
                    <div class="bg-gray-50 rounded-lg p-4">
                        <h4 class="text-sm font-medium text-gray-700 mb-2">Configuration JSON:</h4>
                        <pre class="bg-white p-4 rounded border text-xs overflow-x-auto"><code>{JSON.stringify(selectedOrgConfig, null, 2)}</code></pre>
                        
                        {#if selectedOrgConfig.setups}
                            <div class="mt-6">
                                <h4 class="text-sm font-medium text-gray-700 mb-2">Setups Summary:</h4>
                                <div class="grid grid-cols-1 md:grid-cols-2 gap-4">
                                    {#each Object.entries(selectedOrgConfig.setups) as [setupName, setup]}
                                        <div class="bg-white p-3 rounded border">
                                            <h5 class="font-medium text-sm text-gray-800">{setup.name || setupName}</h5>
                                            <p class="text-xs text-gray-600 mb-1">
                                                {setup.is_default ? '(Default)' : ''}
                                            </p>
                                            {#if setup.providers}
                                                <div class="text-xs">
                                                    <strong>Providers:</strong> {Object.keys(setup.providers).join(', ') || 'None'}
                                                </div>
                                            {/if}
                                        </div>
                                    {/each}
                                </div>
                            </div>
                        {/if}

                        {#if selectedOrgConfig.features}
                            <div class="mt-4">
                                <h4 class="text-sm font-medium text-gray-700 mb-2">Features:</h4>
                                <div class="grid grid-cols-2 md:grid-cols-4 gap-2">
                                    {#each Object.entries(selectedOrgConfig.features).filter(([name]) =>
                                        ['sharing_enabled', 'signup_enabled', 'api_access', 'teams', 'student_uploads', 'creator_uploads'].includes(name)
                                    ) as [feature, enabled]}
                                        <div class="flex items-center text-xs">
                                            <span class="w-2 h-2 rounded-full mr-2 {enabled ? 'bg-green-500' : 'bg-gray-300'}"></span>
                                            <span class="capitalize">{feature.replace('_', ' ')}</span>
                                        </div>
                                    {/each}
                                </div>
                            </div>
                        {/if}

                    </div>
                {/if}
                
                <div class="mt-6 text-center">
                    <button 
                        onclick={closeViewConfigModal}
                        class="bg-gray-300 hover:bg-gray-400 text-gray-800 py-2 px-4 rounded focus:outline-none focus:shadow-outline"
                    >
                        Close
                    </button>
                </div>
            </div>
        </div>
    </div>
{/if}

<!-- Disable User Confirmation Modal (Shared Component) -->
<UserActionModal
    isOpen={showDisableConfirm}
    action="disable"
    isBulk={actionType === 'bulk'}
    targetUser={actionType === 'single' ? targetUser : null}
    selectedCount={selectedUsers.length}
    {localeLoaded}
    onConfirm={confirmDisable}
    onClose={() => { showDisableConfirm = false; }}
/>

<!-- Enable User Confirmation Modal (Shared Component) -->
<UserActionModal
    isOpen={showEnableConfirm}
    action="enable"
    isBulk={actionType === 'bulk'}
    targetUser={actionType === 'single' ? targetUser : null}
    selectedCount={selectedUsers.length}
    {localeLoaded}
    onConfirm={confirmEnable}
    onClose={() => { showEnableConfirm = false; }}
/>

<!-- Delete User Confirmation Modal -->
{#if showDeleteConfirm}
    <div class="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50 flex items-center justify-center">
        <div class="relative mx-auto p-5 border w-full max-w-lg shadow-lg rounded-md bg-white">
            <div class="mt-3">
                <div class="flex items-center mb-4">
                    <svg class="w-6 h-6 text-red-600 mr-2" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"></path>
                    </svg>
                    <h3 class="text-lg font-medium text-gray-900">Delete User</h3>
                </div>
                <div class="mt-2 px-7 py-3">
                    {#if isCheckingDependencies}
                        <p class="text-sm text-gray-600">Checking user dependencies...</p>
                    {:else if userDependencies}
                        <p class="text-sm text-gray-700 mb-3">
                            Are you sure you want to permanently delete <strong>{deleteTargetUser?.name}</strong> ({deleteTargetUser?.email})?
                        </p>
                        
                        {#if userDependencies.has_dependencies}
                            <div class="bg-red-50 border border-red-200 rounded p-3 mb-3">
                                <p class="text-sm text-red-800 font-semibold mb-2">
                                    ⚠️ Cannot delete user - has dependencies:
                                </p>
                                {#if userDependencies.assistant_count > 0}
                                    <div class="mb-2">
                                        <p class="text-sm text-red-700 font-medium">
                                            {userDependencies.assistant_count} Assistant(s):
                                        </p>
                                        <ul class="text-xs text-red-600 list-disc list-inside ml-2">
                                            {#each userDependencies.assistants.slice(0, 5) as assistant}
                                                <li>{assistant.name}</li>
                                            {/each}
                                            {#if userDependencies.assistants.length > 5}
                                                <li>... and {userDependencies.assistants.length - 5} more</li>
                                            {/if}
                                        </ul>
                                    </div>
                                {/if}
                                {#if userDependencies.kb_count > 0}
                                    <div>
                                        <p class="text-sm text-red-700 font-medium">
                                            {userDependencies.kb_count} Knowledge Base(s):
                                        </p>
                                        <ul class="text-xs text-red-600 list-disc list-inside ml-2">
                                            {#each userDependencies.kbs.slice(0, 5) as kb}
                                                <li>{kb.name}</li>
                                            {/each}
                                            {#if userDependencies.kbs.length > 5}
                                                <li>... and {userDependencies.kbs.length - 5} more</li>
                                            {/if}
                                        </ul>
                                    </div>
                                {/if}
                                <p class="text-xs text-red-700 mt-2">
                                    Please delete or reassign these resources before deleting the user.
                                </p>
                            </div>
                        {:else}
                            <div class="bg-green-50 border border-green-200 rounded p-3 mb-3">
                                <p class="text-sm text-green-800">
                                    ✓ User has no dependencies and can be safely deleted.
                                </p>
                            </div>
                        {/if}
                        
                        <p class="text-xs text-gray-600 mt-3">
                            <strong>Note:</strong> This action cannot be undone.
                        </p>
                    {/if}
                </div>
                <div class="flex items-center justify-end gap-3 px-4 py-3">
                    <button 
                        onclick={closeDeleteDialog}
                        class="bg-gray-300 hover:bg-gray-400 text-gray-800 py-2 px-4 rounded focus:outline-none focus:shadow-outline"
                    >
                        Cancel
                    </button>
                    <button 
                        onclick={confirmDelete}
                        disabled={isCheckingDependencies || (userDependencies && userDependencies.has_dependencies)}
                        class="bg-red-600 hover:bg-red-700 text-white py-2 px-4 rounded focus:outline-none focus:shadow-outline disabled:opacity-50 disabled:cursor-not-allowed"
                    >
                        Delete
                    </button>
                </div>
            </div>
        </div>
    </div>
{/if}

    {#if currentView === 'organizations' && migrationSourceOrg}
        <OrganizationMigration source={migrationSourceOrg} schools={organizations} token={$user.token}
            close={() => migrationSourceOrg = null} refresh={fetchOrganizations} />
    {:else if currentView === 'lti-settings'}
        <LtiAccessSettings global={true} />
        <CourseTool />

        <Lti13Settings />

    {:else if currentView === 'cost-management'}
        <!-- Cost Management View -->
        <div class="flex justify-between items-center mb-6">
            <div>
                <h1 class="text-2xl font-semibold text-gray-800">{localeLoaded ? $_('admin.costManagement.title', { default: 'Cost Management' }) : 'Cost Management'}</h1>
                <p class="text-sm text-gray-500 mt-1">{localeLoaded ? $_('admin.costManagement.subtitle', { default: 'Token usage and estimated cost per assistant across the platform.' }) : 'Token usage and estimated cost per assistant across the platform.'}</p>
            </div>
            <button
                onclick={fetchCostData}
                class="inline-flex items-center gap-2 bg-brand text-white py-2 px-4 rounded hover:bg-brand/90 transition-colors text-sm"
                disabled={isLoadingCostData}
            >
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                </svg>
                {localeLoaded ? $_('admin.costManagement.retry', { default: 'Retry' }) : 'Refresh'}
            </button>
        </div>

        {#if isLoadingCostData}
            <div class="bg-white overflow-hidden shadow rounded-lg p-8">
                <div class="flex items-center justify-center">
                    <div class="inline-block animate-spin rounded-full h-6 w-6 border-b-2 border-brand mr-3"></div>
                    <span class="text-gray-500">{localeLoaded ? $_('admin.costManagement.loading', { default: 'Loading usage data...' }) : 'Loading usage data...'}</span>
                </div>
            </div>
        {:else if costDataError}
            <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                <strong class="font-bold">{localeLoaded ? $_('admin.costManagement.errorTitle', { default: 'Error:' }) : 'Error:'} </strong>
                <span>{costDataError}</span>
                <button onclick={fetchCostData} class="ml-4 underline text-sm">{localeLoaded ? $_('admin.costManagement.retry', { default: 'Retry' }) : 'Retry'}</button>
            </div>
        {:else}
            <!-- Summary cards -->
            <div class="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-6">
                <div class="bg-white rounded-lg shadow p-4">
                    <p class="text-xs text-gray-500 uppercase tracking-wide mb-1">Total Estimated Cost</p>
                    <p class="text-2xl font-bold text-gray-800">${costTotals.total_cost.toFixed(4)}</p>
                </div>
                <div class="bg-white rounded-lg shadow p-4">
                    <p class="text-xs text-gray-500 uppercase tracking-wide mb-1">Total Tokens</p>
                    <p class="text-2xl font-bold text-gray-800">{costTotals.total_tokens.toLocaleString()}</p>
                    <p class="text-xs text-gray-400 mt-0.5">Prompt: {costTotals.prompt_tokens.toLocaleString()} · Completion: {costTotals.completion_tokens.toLocaleString()}</p>
                </div>
                <div class="bg-white rounded-lg shadow p-4">
                    <p class="text-xs text-gray-500 uppercase tracking-wide mb-1">{teamText($takeoverLocale).personalAssistants}</p>
                    <p class="text-2xl font-bold text-gray-800">{costData.length}</p>
                    <p class="text-xs text-gray-400 mt-0.5">{costData.filter(a => a.quota_exceeded).length} quota exceeded</p>
                </div>
            </div>

            {#if teamCosts.total_tokens || teamCosts.cost_usd}
                <p class="mb-4 text-sm text-gray-600" data-team-cost-hint>{teamText($takeoverLocale).costHint}</p>
            {/if}
            <!-- Search filter -->
            <div class="mb-4">
                <input
                    type="text"
                    bind:value={costSearch}
                    placeholder="Search by assistant name, owner, organization or model..."
                    class="w-full sm:w-80 px-3 py-2 border border-gray-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-brand"
                />
            </div>

            {#if filteredCostData.length === 0}
                <div class="bg-white rounded-lg shadow p-8 text-center text-gray-500">
                    {costData.length === 0
                        ? (localeLoaded ? $_('admin.costManagement.noData', { default: 'No assistants found.' }) : 'No assistants found.')
                        : 'No assistants match your search.'}
                </div>
            {:else}
                <div class="bg-white rounded-lg shadow overflow-hidden">
                    <div class="overflow-x-auto">
                        <table class="min-w-full divide-y divide-gray-200 text-sm">
                            <thead class="bg-gray-50">
                                <tr>
                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.assistant', { default: 'Assistant' }) : 'Assistant'}
                                    </th>
                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.organization', { default: 'Organization' }) : 'Organization'}
                                    </th>
                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.model', { default: 'Model' }) : 'Model'}
                                    </th>
                                    <th class="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.promptTokens', { default: 'Prompt Tokens' }) : 'Prompt Tokens'}
                                    </th>
                                    <th class="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.completionTokens', { default: 'Completion Tokens' }) : 'Completion Tokens'}
                                    </th>
                                    <th class="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.cost', { default: 'Estimated Cost' }) : 'Estimated Cost'}
                                    </th>
                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.quota', { default: 'Quota' }) : 'Quota'}
                                    </th>
                                    <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">
                                        {localeLoaded ? $_('admin.costManagement.table.status', { default: 'Status' }) : 'Status'}
                                    </th>
                                </tr>
                            </thead>
                            <tbody class="bg-white divide-y divide-gray-200">
                                {#each filteredCostData as assistant (assistant.id)}
                                    <tr
                                        class="cursor-pointer hover:bg-blue-50 {assistant.quota_exceeded ? 'bg-red-50 hover:bg-red-100' : ''}"
                                        onclick={() => openQuotaEditModal(assistant)}
                                        title="Click to edit quota"
                                    >
                                        <td class="px-4 py-3">
                                            <div class="font-medium text-gray-900">{assistant.name}</div>
                                            <div class="text-xs text-gray-400">{assistant.owner}</div>
                                        </td>
                                        <td class="px-4 py-3 text-gray-600">{assistant.organization_name || '—'}</td>
                                        <td class="px-4 py-3">
                                            {#if assistant.model_name}
                                                <span class="inline-flex items-center px-2 py-0.5 rounded text-xs font-medium bg-gray-100 text-gray-700">{assistant.model_name}</span>
                                            {:else}
                                                <span class="text-gray-400">—</span>
                                            {/if}
                                        </td>
                                        <td class="px-4 py-3 text-right tabular-nums text-gray-600">{assistant.prompt_tokens.toLocaleString()}</td>
                                        <td class="px-4 py-3 text-right tabular-nums text-gray-600">{assistant.completion_tokens.toLocaleString()}</td>
                                        <td class="px-4 py-3 text-right tabular-nums font-medium {assistant.cost_usd > 0 ? 'text-gray-800' : 'text-gray-400'}">
                                            ${assistant.cost_usd.toFixed(4)}
                                            {#if assistant.model_name && !assistant.price_known}
                                                <div class="text-xs font-normal text-amber-700">{$_('admin.costManagement.price.unknown')}</div>
                                            {/if}
                                        </td>
                                        <td class="px-4 py-3">
                                            {#if !assistant.quota_enabled}
                                                <span class="text-xs text-gray-400">{localeLoaded ? $_('admin.costManagement.quota.noQuota', { default: 'No quota' }) : 'No quota'}</span>
                                            {:else if assistant.cost_limit_usd != null}
                                                {@const tablePct = (assistant.cost_usd / assistant.cost_limit_usd) * 100}
                                                {@const hasAlert = assistant.alert_thresholds && assistant.alert_thresholds.some(t => t <= tablePct)}
                                                <span class="text-xs text-gray-600">${assistant.cost_limit_usd.toFixed(2)}</span>
                                                <div class="mt-1 w-full bg-gray-200 rounded-full h-1.5">
                                                    <div
                                                        class="h-1.5 rounded-full {assistant.quota_exceeded ? 'bg-red-500' : hasAlert ? 'bg-yellow-400' : 'bg-green-500'}"
                                                        style="width: {Math.min(100, tablePct).toFixed(1)}%"
                                                    ></div>
                                                </div>
                                                <div class="text-xs text-gray-400 mt-0.5">{((assistant.cost_usd / assistant.cost_limit_usd) * 100).toFixed(1)}% used</div>
                                            {/if}
                                        </td>
                                        <td class="px-4 py-3">
                                            {#if assistant.quota_exceeded}
                                                <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-red-100 text-red-700">
                                                    {localeLoaded ? $_('admin.costManagement.quota.exceeded', { default: 'Exceeded' }) : 'Exceeded'}
                                                </span>
                                            {:else if assistant.quota_enabled && assistant.cost_limit_usd != null && !assistant.price_known}
                                                <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-amber-100 text-amber-800">
                                                    {$_('admin.costManagement.price.notApplied')}
                                                </span>
                                            {:else if assistant.quota_enabled}
                                                <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-green-100 text-green-700">
                                                    {localeLoaded ? $_('admin.costManagement.quota.active', { default: 'Active' }) : 'Active'}
                                                </span>
                                            {:else}
                                                <span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-500">
                                                    {localeLoaded ? $_('admin.costManagement.quota.disabled', { default: 'Disabled' }) : 'No quota'}
                                                </span>
                                            {/if}
                                        </td>
                                    </tr>
                                {/each}
                            </tbody>
                        </table>
                    </div>
                </div>
            {/if}
        {/if}

    {:else if currentView === 'user-detail'}
        <!-- User Detail / Profile View -->
        <div class="mb-4">
            <button
                onclick={showUsers}
                class="inline-flex items-center text-sm text-brand hover:text-brand/80 font-medium gap-1"
            >
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                    <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M15 19l-7-7 7-7" />
                </svg>
                {localeLoaded ? $_('admin.users.backToList', { default: 'Back to Users' }) : 'Back to Users'}
            </button>
        </div>
        <UserDashboard
            oversight
            profile={userDetailProfile}
            isLoading={isLoadingUserDetail}
            error={userDetailError}
            onRetry={() => { if (userDetailId) fetchUserDetail(userDetailId); }}
        />
    {/if}

<!-- Organization Members & Roles Modal -->
{#if isMembersModalOpen && membersModalOrg}
    <div class="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50 flex items-center justify-center">
        <div class="relative mx-auto p-5 border w-full max-w-3xl shadow-lg rounded-md bg-white max-h-[90vh] overflow-y-auto">
            <div class="flex justify-between items-center mb-4">
                <h3 class="text-lg leading-6 font-medium text-gray-900">
                    Members: {membersModalOrg.name}
                    <span class="text-sm text-gray-500 font-normal ml-2">({membersModalOrg.slug})</span>
                </h3>
                <button 
                    onclick={closeMembersModal}
                    class="text-gray-400 hover:text-gray-600 transition-colors"
                    aria-label="Close"
                >
                    <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                    </svg>
                </button>
            </div>

            {#if roleUpdateSuccess}
                <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-4 py-2 rounded text-sm">
                    {roleUpdateSuccess}
                </div>
            {/if}

            {#if membersError}
                <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-2 rounded text-sm">
                    {membersError}
                </div>
            {/if}

            {#if isLoadingMembers}
                <div class="text-center py-8 text-gray-500">Loading members...</div>
            {:else if orgMembers.length === 0}
                <div class="text-center py-8">
                    <p class="text-gray-500">No members in this organization.</p>
                    <p class="text-gray-400 text-sm mt-2">Users can join via signup or be assigned by a system admin.</p>
                </div>
            {:else}
                <div class="overflow-x-auto">
                    <table class="min-w-full divide-y divide-gray-200">
                        <thead class="bg-gray-50">
                            <tr>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">User</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Type</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Role</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Status</th>
                                <th class="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Actions</th>
                            </tr>
                        </thead>
                        <tbody class="bg-white divide-y divide-gray-200">
                            {#each orgMembers as member (member.id)}
                                <tr class="hover:bg-gray-50">
                                    <td class="px-4 py-3">
                                        <div class="text-sm font-medium text-gray-900">{member.name || '-'}</div>
                                        <div class="text-xs text-gray-500">{member.email}</div>
                                    </td>
                                    <td class="px-4 py-3">
                                        {#if member.auth_provider === 'lti_creator'}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-blue-100 text-blue-800">LTI Creator</span>
                                        {:else}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-green-100 text-green-800">Creator</span>
                                        {/if}
                                    </td>
                                    <td class="px-4 py-3">
                                        {#if member.role === 'admin'}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-purple-100 text-purple-800">Admin</span>
                                        {:else}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-gray-100 text-gray-800">Member</span>
                                        {/if}
                                    </td>
                                    <td class="px-4 py-3">
                                        {#if member.enabled}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-green-100 text-green-800">Active</span>
                                        {:else}
                                            <span class="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-red-100 text-red-800">Disabled</span>
                                        {/if}
                                    </td>
                                    <td class="px-4 py-3">
                                        {#if member.role === 'admin'}
                                            <button
                                                class="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-amber-700 bg-amber-50 hover:bg-amber-100 border border-amber-200 rounded transition-colors disabled:opacity-50"
                                                title="Demote to Member"
                                                disabled={isUpdatingRole}
                                                onclick={() => updateMemberRole(member.id, 'member')}
                                            >
                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-3.5 h-3.5">
                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M19.5 13.5L12 21m0 0l-7.5-7.5M12 21V3" />
                                                </svg>
                                                Demote
                                            </button>
                                        {:else}
                                            <button
                                                class="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-indigo-700 bg-indigo-50 hover:bg-indigo-100 border border-indigo-200 rounded transition-colors disabled:opacity-50"
                                                title="Promote to Admin"
                                                disabled={isUpdatingRole}
                                                onclick={() => updateMemberRole(member.id, 'admin')}
                                            >
                                                <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-3.5 h-3.5">
                                                    <path stroke-linecap="round" stroke-linejoin="round" d="M4.5 10.5L12 3m0 0l7.5 7.5M12 3v18" />
                                                </svg>
                                                Promote
                                            </button>
                                        {/if}
                                    </td>
                                </tr>
                            {/each}
                        </tbody>
                    </table>
                </div>
                <p class="mt-3 text-xs text-gray-500 italic">
                    Any user, including LTI Creator users, can be promoted to organization admin.
                </p>
            {/if}

            <div class="mt-4 flex justify-end">
                <button 
                    onclick={closeMembersModal}
                    class="bg-gray-300 hover:bg-gray-400 text-gray-800 py-2 px-4 rounded transition-colors"
                >
                    Close
                </button>
            </div>
        </div>
    </div>
{/if}

<!-- Delete Organization Confirmation Modal -->
<ConfirmationModal
    bind:isOpen={showDeleteOrgModal}
    bind:isLoading={isDeletingOrg}
    title="Delete Organization"
    message={`Are you sure you want to delete organization '${orgToDelete}'? This action cannot be undone and will remove all associated data.`}
    confirmText="Delete"
    variant="danger"
    onconfirm={confirmDeleteOrganization}
    oncancel={cancelDeleteOrganization}
/>

<!-- Notification Modal (replaces browser alert() dialogs) -->
<NotificationModal
    bind:isOpen={notification.isOpen}
    title={notification.title}
    message={notification.message}
    variant={notification.variant}
    onclose={() => { notification.isOpen = false; }}
/>

<!-- Quota Edit Modal -->
{#if quotaEditAssistant}
    <div class="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50 flex items-center justify-center" role="dialog" aria-modal="true">
        <div class="relative mx-auto p-6 border w-full max-w-md shadow-lg rounded-md bg-white">
            <!-- Header -->
            <div class="flex justify-between items-start mb-4">
                <div>
                    <h3 class="text-lg font-medium text-gray-900">Quota Settings</h3>
                    <p class="text-sm text-gray-500 mt-0.5 break-all">{quotaEditAssistant.name}</p>
                </div>
                <button
                    onclick={closeQuotaEditModal}
                    class="text-gray-400 hover:text-gray-600 transition-colors ml-4 flex-shrink-0"
                    aria-label="Close"
                >
                    <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                        <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M6 18L18 6M6 6l12 12" />
                    </svg>
                </button>
            </div>

            <!-- Current spend info -->
            <div class="bg-gray-50 rounded-md px-4 py-3 mb-5 grid grid-cols-2 gap-3 text-sm">
                <div>
                    <div class="text-xs text-gray-400 uppercase tracking-wide mb-0.5">Current spend</div>
                    <div class="font-semibold text-gray-800">${quotaEditAssistant.cost_usd.toFixed(4)}</div>
                </div>
                <div>
                    <div class="text-xs text-gray-400 uppercase tracking-wide mb-0.5">Total tokens</div>
                    <div class="font-semibold text-gray-800">{quotaEditAssistant.total_tokens.toLocaleString()}</div>
                </div>
                {#if quotaEditAssistant.model_name}
                <div class="col-span-2">
                    <div class="text-xs text-gray-400 uppercase tracking-wide mb-0.5">Model</div>
                    <div class="text-gray-700">{quotaEditAssistant.model_name}</div>
                </div>
                {/if}
            </div>

            {#if quotaEditAssistant.model_name && !quotaEditAssistant.price_known}
                <form class="mb-5 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950" data-model-price
                    onsubmit={(e) => { e.preventDefault(); saveModelPrice(); }}>
                    <p>{$_('admin.costManagement.price.explain', { values: { model: quotaEditAssistant.model_name } })}</p>
                    {#if ['openai', 'anthropic'].includes(quotaEditAssistant.provider)}
                        <div class="mt-2 flex flex-wrap items-end gap-2">
                            <label class="flex-1 text-xs">{$_('admin.costManagement.price.input')}
                                <input type="number" min="0" step="any" required bind:value={priceInput} class="mt-1 block w-full rounded-md border border-gray-300 px-2 py-1 text-sm" />
                            </label>
                            <label class="flex-1 text-xs">{$_('admin.costManagement.price.output')}
                                <input type="number" min="0" step="any" required bind:value={priceOutput} class="mt-1 block w-full rounded-md border border-gray-300 px-2 py-1 text-sm" />
                            </label>
                            <button type="submit" disabled={isSavingPrice} class="rounded-md bg-brand px-3 py-1.5 text-sm text-white disabled:opacity-60">{$_('admin.costManagement.price.save')}</button>
                        </div>
                    {/if}
                </form>
            {/if}

            <!-- Form -->
            <form onsubmit={(e) => { e.preventDefault(); saveQuota(); }}>
                <!-- Enable toggle -->
                <div class="flex items-center justify-between mb-5">
                    <div>
                        <label for="quota-enabled" class="text-sm font-medium text-gray-700">Enable quota enforcement</label>
                        <p class="text-xs text-gray-400 mt-0.5">When enabled, completions are blocked once the limit is reached.</p>
                    </div>
                    <button
                        type="button"
                        id="quota-enabled"
                        role="switch"
                        aria-checked={quotaEditEnabled}
                        onclick={() => { quotaEditEnabled = !quotaEditEnabled; }}
                        class="relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-brand focus:ring-offset-2 {quotaEditEnabled ? 'bg-brand' : 'bg-gray-200'}"
                    >
                        <span class="sr-only">Enable quota</span>
                        <span class="pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out {quotaEditEnabled ? 'translate-x-5' : 'translate-x-0'}"></span>
                    </button>
                </div>

                <!-- Cost limit input -->
                <div class="mb-5">
                    <label for="quota-limit" class="block text-sm font-medium text-gray-700 mb-1">
                        Cost limit (USD)
                        <span class="font-normal text-gray-400">— leave blank for unlimited</span>
                    </label>
                    <div class="relative">
                        <span class="absolute inset-y-0 left-0 flex items-center pl-3 text-gray-400 text-sm pointer-events-none">$</span>
                        <input
                            type="number"
                            id="quota-limit"
                            min="0"
                            step="0.01"
                            placeholder="e.g. 5.00"
                            bind:value={quotaEditLimitStr}
                            disabled={!quotaEditEnabled}
                            class="block w-full pl-7 pr-3 py-2 border border-gray-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-brand disabled:bg-gray-50 disabled:text-gray-400"
                        />
                    </div>
                    {#if quotaEditEnabled && quotaEditLimitStr && quotaEditAssistant.cost_usd > 0}
                        {@const limit = parseFloat(quotaEditLimitStr)}
                        {#if !isNaN(limit) && limit > 0}
                            {@const currentPct = (quotaEditAssistant.cost_usd / limit) * 100}
                            {@const breakpoints = quotaEditAlertThresholdsStr.split(',').map(s=>parseFloat(s.trim())).filter(p=>!isNaN(p))}
                            {@const breached = breakpoints.filter(p => p <= currentPct).sort((a,b)=>b-a)[0]}
                            <div class="mt-2">
                                <div class="w-full bg-gray-200 rounded-full h-1.5 flex mb-1">
                                    <div
                                        class="h-1.5 rounded-full {quotaEditAssistant.cost_usd >= limit ? 'bg-red-500' : breached ? 'bg-yellow-400' : 'bg-green-500'}"
                                        style="width: {Math.min(100, currentPct).toFixed(1)}%"
                                    ></div>
                                </div>
                                <div class="flex justify-between items-center text-xs mt-1">
                                    <span class="text-gray-400">{currentPct.toFixed(1)}% of limit used</span>
                                    {#if quotaEditAssistant.cost_usd >= limit}
                                        <span class="text-red-600 font-medium flex items-center">
                                            <svg class="w-3 h-3 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                                            </svg>
                                            Limit exceeded
                                        </span>
                                    {:else if breached}
                                        <span class="text-yellow-600 font-medium flex items-center bg-yellow-50 px-1.5 py-0.5 rounded">
                                            <svg class="w-3 h-3 mr-1" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                                              <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
                                            </svg>
                                            Threshold {breached}% reached
                                        </span>
                                    {/if}
                                </div>
                            </div>
                        {/if}
                    {/if}
                </div>

                <!-- Alert Thresholds input -->
                <div class="mb-5">
                    <label for="quota-alerts" class="block text-sm font-medium text-gray-700 mb-1">
                        Alert thresholds (%)
                        <span class="font-normal text-gray-400">— comma separated percentages</span>
                    </label>
                    <div class="relative">
                        <span class="absolute inset-y-0 left-0 flex items-center pl-3 text-gray-400 text-sm pointer-events-none">
                            <svg xmlns="http://www.w3.org/2000/svg" fill="none" viewBox="0 0 24 24" stroke-width="1.5" stroke="currentColor" class="w-4 h-4">
                              <path stroke-linecap="round" stroke-linejoin="round" d="M14.857 17.082a23.848 23.848 0 005.454-1.31A8.967 8.967 0 0118 9.75v-.7V9A6 6 0 006 9v.75a8.967 8.967 0 01-2.312 6.022c1.733.64 3.56 1.085 5.455 1.31m5.714 0a24.255 24.255 0 01-5.714 0m5.714 0a3 3 0 11-5.714 0" />
                            </svg>
                        </span>
                        <input
                            type="text"
                            id="quota-alerts"
                            placeholder="e.g. 50, 80"
                            bind:value={quotaEditAlertThresholdsStr}
                            class="block w-full pl-9 pr-3 py-2 border border-gray-300 rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-brand"
                        />
                    </div>
                    <p class="text-xs text-gray-400 mt-1">Receive notifications when usage reaches these percentages of the cost limit.</p>
                </div>

                <!-- Feedback messages -->
                {#if quotaSaveError}
                    <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-3 py-2 rounded text-sm">
                        {quotaSaveError}
                    </div>
                {/if}
                {#if quotaSaveSuccess}
                    <div class="mb-4 bg-green-100 border border-green-400 text-green-700 px-3 py-2 rounded text-sm">
                        {quotaSaveSuccess}
                    </div>
                {/if}

                <!-- Actions -->
                <div class="flex justify-end gap-3">
                    <button
                        type="button"
                        onclick={closeQuotaEditModal}
                        class="px-4 py-2 text-sm font-medium text-gray-700 bg-white border border-gray-300 rounded-md hover:bg-gray-50 transition-colors"
                        disabled={isSavingQuota}
                    >
                        Cancel
                    </button>
                    <button
                        type="submit"
                        class="px-4 py-2 text-sm font-medium text-white bg-brand border border-transparent rounded-md hover:bg-brand/90 transition-colors disabled:opacity-60 inline-flex items-center gap-2"
                        disabled={isSavingQuota}
                    >
                        {#if isSavingQuota}
                            <svg class="animate-spin h-4 w-4" fill="none" viewBox="0 0 24 24">
                                <circle class="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" stroke-width="4"></circle>
                                <path class="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z"></path>
                            </svg>
                            Saving...
                        {:else}
                            Save quota
                        {/if}
                    </button>
                </div>
            </form>
        </div>
    </div>
{/if}

<style>
    /* Add specific styles if needed, though Tailwind should cover most */
</style>
