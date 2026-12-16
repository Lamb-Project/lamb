<script>
  import { base } from '$app/paths';
  import CreatorHelp from '$lib/help/CreatorHelp.svelte';
  import { VERSION_INFO } from '$lib/version.js';
  import { _, locale } from '$lib/i18n';
  
  // Format version display: v0.1 (commit_hash)
  let versionDisplay = `v${VERSION_INFO.version} (${VERSION_INFO.commit})`;
</script>

<footer class="bg-white border-t border-gray-200 mt-auto">
  <div class="max-w-7xl mx-auto py-4 px-4 sm:px-6 lg:px-8">
    <div class="flex items-center justify-center space-x-3 text-sm text-gray-600">
      <!-- Small LAMB logo -->
      <img src="{base}/img/lamb_1.png" alt="LAMB Logo" class="h-8">
      
      <!-- Footer text -->
      <div class="flex flex-wrap items-center justify-center gap-x-2">
        <span class="font-semibold text-gray-900">LAMB</span>
        <span>{$locale ? $_('app.tagline', { default: 'Learning Assistants Manager and Builder' }) : 'Learning Assistants Manager and Builder'}</span>
        <span class="text-gray-400" title="Version: {VERSION_INFO.version}, Commit: {VERSION_INFO.commit}, Branch: {VERSION_INFO.branch}, Build Date: {VERSION_INFO.buildDate}">{versionDisplay}</span>
        <span aria-hidden="true" class="text-gray-400">•</span>
        <CreatorHelp />
        <span aria-hidden="true" class="text-gray-400">•</span>
        <a 
          href="https://lamb-project.org" 
          target="_blank" 
          rel="noopener noreferrer"
          class="text-[#2271b3] hover:text-[#195a91] underline"
        >
          lamb-project.org
        </a>
      </div>
    </div>
  </div>
</footer>

