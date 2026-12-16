<script>
    import { untrack } from 'svelte';
    import { _ } from '$lib/i18n';
    import { getApiUrl } from '$lib/config';
    import axios from 'axios';

    /**
     * @typedef {Object} OrgFormData
     * @property {string} slug
     * @property {string} name
     * @property {number|null} admin_user_id
     * @property {boolean} signup_enabled
     * @property {string} signup_key
     * @property {boolean} use_system_baseline
     */

    /**
     * @typedef {Object} SystemUser
     * @property {number} id
     * @property {string} email
     * @property {string} name
     * @property {string} role
     * @property {number} joined_at
     */

    // Props
    let {
        isOpen = $bindable(false),
        localeLoaded = false,
        getAuthToken,
        onSuccess = () => {},
        onClose = () => {}
    } = $props();

    /** @param {string} key @param {string} fallback */
    function label(key, fallback) {
        return localeLoaded ? $_('admin.newOrganization.' + key, { default: fallback }) : fallback;
    }

    // --- Form State ---
    /** @type {OrgFormData} */
    let newOrg = $state(getDefaultOrgData());
    let isCreatingOrg = $state(false);
    /** @type {string | null} */
    let createOrgError = $state(null);
    let createOrgSuccess = $state(false);

    // --- System Org Users for Admin Selection ---
    /** @type {Array<SystemUser>} */
    let systemOrgUsers = $state([]);
    let isLoadingSystemUsers = $state(false);
    /** @type {string | null} */
    let systemUsersError = $state(null);

    /**
     * Get default organization form data
     * @returns {OrgFormData}
     */
    function getDefaultOrgData() {
        return {
            slug: '',
            name: '',
            admin_user_id: null,
            signup_enabled: false,
            signup_key: '',
            use_system_baseline: true
        };
    }

    /**
     * Reset form to default state
     */
    function resetForm() {
        newOrg = getDefaultOrgData();
        createOrgError = null;
        createOrgSuccess = false;
    }

    /**
     * Fetch system organization users for admin selection
     */
    async function fetchSystemOrgUsers() {
        if (isLoadingSystemUsers) {
            return;
        }
        
        isLoadingSystemUsers = true;
        systemUsersError = null;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error(localeLoaded ? $_('admin.organizations.errors.authTokenNotFound') : 'Authentication token not found. Please log in again.');
            }

            const apiUrl = getApiUrl('/admin/organizations/system/users');

            const response = await axios.get(apiUrl, {
                headers: {
                    'Authorization': `Bearer ${token}`
                }
            });

            if (response.data && Array.isArray(response.data)) {
                systemOrgUsers = response.data;
            } else {
                throw new Error(label('invalidResponse', "Unexpected response when loading system users."));
            }
        } catch (err) {
            console.error('Error fetching system org users:', err);
            if (axios.isAxiosError(err) && err.response?.status === 401) {
                systemUsersError = label('denied', "Administrator permissions are required.");
            } else if (axios.isAxiosError(err) && err.response?.data?.detail) {
                systemUsersError = err.response.data.detail;
            } else if (err instanceof Error) {
                systemUsersError = err.message;
            } else {
                systemUsersError = label('couldNotLoad', "Could not load system users.");
            }
            systemOrgUsers = [];
        } finally {
            isLoadingSystemUsers = false;
        }
    }

    /**
     * Handle organization creation form submission
     * @param {SubmitEvent} e - The form submission event
     */
    async function handleCreateOrganization(e) {
        e.preventDefault();
        
        // Read values directly from DOM via FormData (more reliable with automated testing)
        const form = /** @type {HTMLFormElement} */ (e.target);
        const formDataObj = new FormData(form);
        const slug = /** @type {string} */ (formDataObj.get('org_slug') || '').toString().trim();
        const name = /** @type {string} */ (formDataObj.get('org_name') || '').toString().trim();
        const adminUserId = /** @type {string} */ (formDataObj.get('admin_user_id') || '').toString();
        const signupEnabled = formDataObj.get('signup_enabled') === 'on';
        const signupKey = /** @type {string} */ (formDataObj.get('signup_key') || '').toString();
        const useSystemBaseline = formDataObj.get('use_system_baseline') === 'on';
        
        // Basic form validation
        if (!slug || !name) {
            createOrgError = localeLoaded ? $_('admin.organizations.errors.fillRequired', { default: 'Please fill in all required fields.' }) : 'Please fill in all required fields.';
            return;
        }
        
        // Validate slug format (URL-friendly)
        if (!/^[a-z0-9-]+$/.test(slug)) {
            createOrgError = localeLoaded ? $_('admin.organizations.errors.slugInvalid', { default: 'Slug must contain only lowercase letters, numbers, and hyphens.' }) : 'Slug must contain only lowercase letters, numbers, and hyphens.';
            return;
        }
        
        // Validate signup key if signup is enabled
        if (signupEnabled && (!signupKey || signupKey.length < 8)) {
            createOrgError = localeLoaded ? $_('admin.organizations.errors.signupKeyLength', { default: 'Signup key must be at least 8 characters long when signup is enabled.' }) : 'Signup key must be at least 8 characters long when signup is enabled.';
            return;
        }
        
        if (signupEnabled && !/^[a-zA-Z0-9][a-zA-Z0-9_-]{6,62}[a-zA-Z0-9]$/.test(signupKey)) {
            createOrgError = label('keyHint', "Use a unique key of 8 to 64 letters, numbers, hyphens or underscores. Start and end with a letter or number.");
            return;
        }
        
        createOrgError = null;
        isCreatingOrg = true;
        
        try {
            const token = getAuthToken();
            if (!token) {
                throw new Error(localeLoaded ? $_('admin.organizations.errors.authTokenNotFound', { default: 'Authentication token not found. Please log in again.' }) : 'Authentication token not found. Please log in again.');
            }
            
            // Use the enhanced endpoint with admin assignment
            const apiUrl = getApiUrl('/admin/organizations/enhanced');
            
            // Prepare the payload (admin_user_id is optional)
            const payload = {
                slug: slug,
                name: name,
                admin_user_id: (adminUserId && adminUserId !== 'null' && adminUserId !== '') ? parseInt(adminUserId) : null,
                signup_enabled: signupEnabled,
                signup_key: signupEnabled ? signupKey.trim() : null,
                use_system_baseline: useSystemBaseline
            };
            
            const response = await axios.post(apiUrl, payload, {
                headers: {
                    'Authorization': `Bearer ${token}`,
                    'Content-Type': 'application/json'
                }
            });
            
            if (response.data) {
                createOrgSuccess = true;
                // Wait 1.5 seconds to show success message, then close modal and refresh list
                setTimeout(() => {
                    closeModal();
                    onSuccess();
                }, 1500);
            } else {
                throw new Error(localeLoaded ? $_('admin.organizations.errors.createFailed', { default: 'Failed to create organization.' }) : 'Failed to create organization.');
            }
        } catch (err) {
            console.error('Error creating organization:', err);
            if (axios.isAxiosError(err) && err.response?.data?.detail) {
                createOrgError = err.response.data.detail;
            } else if (err instanceof Error) {
                createOrgError = err.message;
            } else {
                createOrgError = localeLoaded 
                    ? $_('admin.organizations.errors.unknownError', { default: 'An unknown error occurred while creating the organization.' })
                    : 'An unknown error occurred while creating the organization.';
            }
        } finally {
            isCreatingOrg = false;
        }
    }

    /**
     * Close the modal and reset state
     */
    function closeModal() {
        isOpen = false;
        // Clear any previous state
        createOrgError = null;
        onClose();
    }

    // Effect to fetch users and reset form when modal opens
    // Use untrack to prevent infinite loops - only track isOpen, not state inside the callbacks
    $effect(() => {
        if (isOpen) {
            untrack(() => {
                resetForm();
                fetchSystemOrgUsers();
            });
        }
    });
</script>

{#if isOpen}
    <div class="fixed inset-0 bg-gray-600 bg-opacity-50 overflow-y-auto h-full w-full z-50 p-3">
        <div class="relative mx-auto my-6 p-5 border w-full max-w-2xl shadow-lg rounded-md bg-white">
            <div class="mt-3">
                <h3 class="text-lg leading-6 font-medium text-gray-900 text-center">
                    {localeLoaded ? $_('admin.organizations.create.title', { default: 'Create New Organization' }) : 'Create New Organization'}
                </h3>
                
                {#if createOrgSuccess}
                    <div class="mt-4 bg-green-100 border border-green-400 text-green-700 px-4 py-3 rounded relative" role="alert">
                        <span class="block sm:inline">{localeLoaded ? $_('admin.organizations.create.success', { default: 'Organization created successfully!' }) : 'Organization created successfully!'}</span>
                    </div>
                {:else}
                    <form class="mt-4" onsubmit={handleCreateOrganization}>
                        {#if createOrgError}
                            <div class="mb-4 bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded relative" role="alert">
                                <span class="block sm:inline">{createOrgError}</span>
                            </div>
                        {/if}
                        
                        <div class="grid grid-cols-1 md:grid-cols-2 gap-4 mb-4">
                            <div class="text-left">
                                <label for="org_slug" class="block text-gray-700 text-sm font-bold mb-2">
                                    {localeLoaded ? $_('admin.organizations.create.slug', { default: 'Slug' }) : 'Slug'} *
                                </label>
                                <input 
                                    type="text" 
                                    id="org_slug" 
                                    name="org_slug"
                                    class="shadow appearance-none border rounded w-full py-2 px-3 text-gray-700 leading-tight focus:outline-none focus:shadow-outline" 
                                    bind:value={newOrg.slug} 
                                    required 
                                    pattern="[a-z0-9\-]+"
                                    title={label('slugHint', "Use lowercase letters, digits and hyphens in this identifier.")}
                                />
                                <p class="text-gray-600 text-xs mt-1">
                                    {label('slugHint', "Use lowercase letters, digits and hyphens in this identifier.")}
                                </p>
                            </div>
                            
                            <div class="text-left">
                                <label for="org_name" class="block text-gray-700 text-sm font-bold mb-2">
                                    {localeLoaded ? $_('admin.organizations.create.name', { default: 'Name' }) : 'Name'} *
                                </label>
                                <input 
                                    type="text" 
                                    id="org_name" 
                                    name="org_name"
                                    class="shadow appearance-none border rounded w-full py-2 px-3 text-gray-700 leading-tight focus:outline-none focus:shadow-outline" 
                                    bind:value={newOrg.name} 
                                    required 
                                />
                            </div>
                        </div>

                        <!-- Admin User Selection (Optional) -->
                        <div class="mb-4 text-left">
                            <label for="admin_user" class="block text-gray-700 text-sm font-bold mb-2">
                                {label('administrator', "Organization admin")}
                                <span class="text-gray-400 font-normal text-xs ml-1">{label('optional', "(optional)")}</span>
                            </label>
                            {#if isLoadingSystemUsers}
                                <div class="text-gray-500 text-sm">{label('loading', "Loading system users…")}</div>
                            {:else if systemUsersError}
                                <div class="text-red-500 text-sm">{systemUsersError}</div>
                            {:else}
                                <select 
                                    id="admin_user"
                                    name="admin_user_id"
                                    class="shadow appearance-none border rounded w-full py-2 px-3 text-gray-700 leading-tight focus:outline-none focus:shadow-outline"
                                    bind:value={newOrg.admin_user_id}
                                >
                                    <option value={null}>{label('later', "Assign later")}</option>
                                    {#each systemOrgUsers.filter(user => user.role !== 'admin') as user}
                                        <option value={user.id}>{user.name} ({user.email}) - {user.role === 'member' ? label('member', "member") : user.role}</option>
                                    {/each}
                                </select>
                            {/if}
                            <p class="text-gray-600 text-xs mt-1">
                                {label('handover', "Selecting a Creator moves their account from the system organization and makes them an administrator here. System administrators must stay in the system organization. You can leave this blank and promote a member later.")}
                            </p>
                        </div>

                        <!-- Signup Configuration -->
                        <div class="mb-4 text-left">
                            <h4 class="block text-gray-700 text-sm font-bold mb-2">{label('signup', "Teacher signup")}</h4>
                            <div id="signup_config_section" class="mb-3">
                                <label class="flex items-center">
                                    <input type="checkbox" name="signup_enabled" bind:checked={newOrg.signup_enabled} class="mr-2">
                                    <span class="text-sm">{label('enable', "Enable signup with an organization key")}</span>
                                </label>
                            </div>
                            
                            {#if newOrg.signup_enabled}
                                <div>
                                    <label for="signup_key" class="block text-gray-600 text-sm mb-1">{label('key', "Signup key")} *</label>
                                    <input 
                                        type="text" 
                                        id="signup_key"
                                        name="signup_key"
                                        class="shadow appearance-none border rounded w-full py-2 px-3 text-gray-700 leading-tight focus:outline-none focus:shadow-outline" 
                                        bind:value={newOrg.signup_key} 
                                        required={newOrg.signup_enabled}
                                        pattern="[a-zA-Z0-9][a-zA-Z0-9_\-]+[a-zA-Z0-9]"
                                        title={label('keyHint', "Use a unique key of 8 to 64 letters, numbers, hyphens or underscores. Start and end with a letter or number.")}
                                        minlength="8"
                                        maxlength="64"
                                    />
                                    <p class="text-gray-600 text-xs mt-1">
                                        {label('keyHint', "Use a unique key of 8 to 64 letters, numbers, hyphens or underscores. Start and end with a letter or number.")}
                                    </p>
                                </div>
                            {/if}
                        </div>

                        <!-- System Baseline Option -->
                        <div class="mb-4 text-left">
                            <label class="flex items-center">
                                <input type="checkbox" name="use_system_baseline" bind:checked={newOrg.use_system_baseline} class="mr-2">
                                <span class="text-sm">{label('copy', "Copy settings from the system organization")}</span>
                            </label>
                            <p class="text-gray-600 text-xs mt-1">
                                {label('copyHint', "This makes a one-time copy of the system organization's settings, including provider credentials. Leave it unchecked to set up providers separately.")}
                            </p>
                        </div>

                        <div class="flex items-center justify-between">
                            <button 
                                type="button" 
                                onclick={closeModal}
                                class="bg-gray-300 hover:bg-gray-400 text-gray-800 py-2 px-4 rounded focus:outline-none focus:shadow-outline" 
                            >
                                {localeLoaded ? $_('admin.organizations.create.cancel', { default: 'Cancel' }) : 'Cancel'}
                            </button>
                            <button 
                                type="submit" 
                                class="bg-brand text-white font-bold py-2 px-4 rounded focus:outline-none focus:shadow-outline disabled:opacity-50"
                                disabled={isCreatingOrg}
                            >
                                {isCreatingOrg 
                                    ? (localeLoaded ? $_('admin.organizations.create.creating', { default: 'Creating...' }) : 'Creating...') 
                                    : (localeLoaded ? $_('admin.organizations.create.create', { default: 'Create Organization' }) : 'Create Organization')}
                            </button>
                        </div>
                    </form>
                {/if}
            </div>
        </div>
    </div>
{/if}
