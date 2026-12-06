<template>
  <div class="ws" :data-theme="theme">
    <a class="ws-skip" href="#ws-content">Skip to content</a>
    <button v-if="menuOpen" class="ws-scrim" tabindex="-1" aria-label="Close navigation" @click="closeDrawer"></button>
    <nav id="ws-navigation" class="ws-side" :class="{ open: menuOpen }" :inert="isMobile && !menuOpen" aria-label="Workspace" @keydown="trapDrawerFocus">
      <div class="ws-brand-row"><RouterLink to="/" class="ws-brand" @click="menuOpen = false"><MarketMirrorLogo :size="30" /><span>MarketMirror</span></RouterLink><button v-if="isMobile" class="ws-drawer-close" aria-label="Close navigation" title="Close navigation" @click="closeDrawer"><X :size="18" /></button></div>
      <button v-if="canEdit" ref="newChatButton" class="ws-new-chat" @click="newChat"><Plus :size="17" />New chat</button>
      <div class="ws-search-sticky">
        <div class="ws-search">
          <Search :size="16" aria-hidden="true" />
          <input ref="searchBox" v-model="search" type="search" placeholder="Search projects, chats, runs and skills" aria-label="Search projects, chats and runs" aria-describedby="ws-search-count" @keydown="onSearchKeydown" />
          <button v-if="search" class="ws-clear-search" aria-label="Clear search" @click="search = ''; searchBox?.focus()"><X :size="14" /></button>
          <kbd v-else>{{ isMac ? '⌘ K' : 'Ctrl K' }}</kbd>
        </div>
      </div>
      <div class="ws-side-scroll" @keydown="onResultsKeydown">
        <div v-if="!search.trim()" class="ws-nav ws-primary-nav">
          <RouterLink to="/workspace" :class="{ active: view === 'dashboard' }" :aria-current="view === 'dashboard' ? 'page' : undefined" @click="menuOpen = false"><LayoutDashboard class="ico" />Overview</RouterLink>
          <RouterLink to="/workspace/reports" :class="{ active: view === 'reports' }" :aria-current="view === 'reports' ? 'page' : undefined" @click="menuOpen = false"><ChartNoAxesCombined class="ico" />Reports</RouterLink>
          <RouterLink to="/workspace/compare" :class="{ active: view === 'compare' }" :aria-current="view === 'compare' ? 'page' : undefined" @click="menuOpen = false"><GitCompare class="ico" />Compare</RouterLink>
          <RouterLink to="/workspace/skills" :class="{ active: view === 'skills' }" :aria-current="view === 'skills' ? 'page' : undefined" @click="menuOpen = false"><Shapes class="ico" />Skills</RouterLink>
          <RouterLink v-if="!signedIn" to="/workspace/connectors" :class="{ active: view === 'connectors' }" :aria-current="view === 'connectors' ? 'page' : undefined" @click="menuOpen = false"><Plug class="ico" />Connections</RouterLink>
        </div>
        <p v-else-if="searchResultCount" id="ws-search-count" class="ws-search-caption" role="status" aria-live="polite">{{ searchResultCount }} {{ plural(searchResultCount, { one: 'result', other: 'results' }) }}</p>
        <section v-if="!search.trim() && (pinnedChats.length || pinnedRuns.length)" class="ws-side-section" aria-labelledby="ws-pinned-heading">
          <div class="ws-section-heading"><span id="ws-pinned-heading">Pinned</span></div>
          <div class="ws-history">
            <div v-for="c in pinnedChats" :key="`pin-${c.id}`" class="ws-chat-row"><form v-if="editingChat === c.id" class="ws-chat-inline-form" @submit.prevent="finishInlineRename"><input v-model="renameTitle" data-inline-chat-name aria-label="Rename chat" maxlength="120" @blur="finishInlineRename" @keydown.esc="editingChat = ''" /><span v-if="renameError" role="alert">{{ renameError }}</span></form><RouterLink v-else :to="chatLink(c)" :class="{active:route.query.chat === c.id}" :aria-current="route.query.chat === c.id ? 'page' : undefined" :title="c.title" @click="menuOpen = false"><Pin :size="14" /><span>{{ c.title }}</span><LoaderCircle v-if="workingChats.has(c.id)" class="ws-chat-working" :size="13" aria-label="Response in progress" /></RouterLink><ChatRowMenu v-if="canEdit && editingChat !== c.id" :chat="c" /></div>
            <div v-for="r in pinnedRuns" :key="r.name" class="ws-chat-row"><RouterLink :to="runLink(r.name)" :class="{ active: isOpenRun(r.name) }" :title="r.title" @click="menuOpen = false"><Pin :size="14" /><span>{{ r.title }}</span></RouterLink><button class="ws-chat-move ws-pin-run" aria-pressed="true" :aria-label="`Unpin ${r.title}`" title="Unpin" @click="togglePin(r.name)"><PinOff :size="14" /></button></div>
          </div>
        </section>
        <section v-if="!search.trim() || filteredProjects.length" class="ws-side-section" aria-labelledby="ws-projects-heading">
          <div class="ws-section-heading"><button id="ws-projects-heading" class="ws-section-toggle" :aria-expanded="sectionOpen('projects')" aria-controls="ws-projects-list" @click="toggleSection('projects')">Projects<ChevronDown :size="13" aria-hidden="true" /></button><button v-if="canEdit" aria-label="Create project" title="Create project" @click="createProject"><Plus :size="15" /></button></div>
          <div v-show="sectionOpen('projects')" id="ws-projects-list" class="ws-history">
            <RouterLink v-for="p in shownProjects" :key="p.id" :to="{path:'/',query:{project:p.id}}" :class="{active: route.query.project === p.id}" :aria-current="route.query.project === p.id && !route.query.chat ? 'page' : undefined" :title="p.name" @click="menuOpen = false"><FolderOpen :size="14" /><span>{{ p.name }}</span></RouterLink>
            <RouterLink v-if="!search.trim() && projects.length" class="ws-show-all" to="/workspace/projects" :aria-current="view === 'projects' ? 'page' : undefined" @click="menuOpen = false"><span>{{ projects.length > SIDEBAR_LIMIT ? `All projects (${projects.length})` : 'Manage projects' }}</span></RouterLink>
            <div v-if="projectsError && !search.trim()" class="ws-side-alert" role="alert"><CircleAlert :size="14" aria-hidden="true" /><span>Projects could not load.</span><button class="ws-retry" @click="loadProjects">Retry</button></div>
            <button v-else-if="!projects.length && !search.trim() && canEdit" class="ws-empty-project" @click="createProject"><Plus :size="14" />Create your first project</button>
            <p v-else-if="!projects.length && !search.trim()" class="ws-side-empty">No projects yet.</p>
          </div>
        </section>
        <section v-if="!search.trim() || filteredChats.length" class="ws-side-section" aria-labelledby="ws-chats-heading">
          <div class="ws-section-heading"><button id="ws-chats-heading" class="ws-section-toggle" :aria-expanded="sectionOpen('chats')" aria-controls="ws-chats-list" @click="toggleSection('chats')">Your chats<ChevronDown :size="13" aria-hidden="true" /></button></div>
          <div v-show="sectionOpen('chats')" id="ws-chats-list" class="ws-history"><div v-for="c in shownChats" :key="c.id" class="ws-chat-row"><form v-if="editingChat === c.id" class="ws-chat-inline-form" @submit.prevent="finishInlineRename"><input v-model="renameTitle" data-inline-chat-name aria-label="Rename chat" maxlength="120" @blur="finishInlineRename" @keydown.esc="editingChat = ''" /><span v-if="renameError" role="alert">{{ renameError }}</span></form><RouterLink v-else :to="chatLink(c)" :class="{active:route.query.chat === c.id}" :aria-current="route.query.chat === c.id ? 'page' : undefined" :title="c.title" @click="menuOpen = false"><MessageSquare :size="14" /><span>{{ c.title }}</span><LoaderCircle v-if="workingChats.has(c.id)" class="ws-chat-working" :size="13" aria-label="Response in progress" /><i v-else-if="route.query.chat === c.id" class="ws-current-chat-dot" aria-hidden="true"></i></RouterLink><ChatRowMenu v-if="canEdit && editingChat !== c.id" :chat="c" /></div>
            <button v-if="!search.trim() && unpinnedChats.length > SIDEBAR_LIMIT" class="ws-show-all" :aria-expanded="showAllChats" aria-controls="ws-chats-list" @click="showAllChats = !showAllChats"><span>{{ showAllChats ? 'Show fewer' : `Show all ${unpinnedChats.length}` }}</span></button>
            <p v-if="!chats.length && !search.trim()" class="ws-side-empty">Your conversations appear here.</p>
          </div>
        </section>
        <section v-if="!search.trim() || filteredRuns.length" class="ws-side-section" aria-labelledby="ws-runs-heading">
          <div class="ws-section-heading"><button id="ws-runs-heading" class="ws-section-toggle" :aria-expanded="sectionOpen('runs')" aria-controls="ws-runs-list" @click="toggleSection('runs')">Saved runs<ChevronDown :size="13" aria-hidden="true" /></button></div>
          <div id="ws-runs-list" class="ws-history"><div v-for="r in visibleRuns" :key="r.name"><RouterLink :to="runLink(r.name)" :class="{ active: isOpenRun(r.name) }" :title="r.title" @click="menuOpen = false"><ChartNoAxesCombined :size="14" /><span>{{ r.title }}</span></RouterLink><button class="ws-chat-move ws-pin-run" :aria-pressed="pins.includes(r.name)" :aria-label="`${pins.includes(r.name) ? 'Unpin' : 'Pin'} ${r.title}`" :title="pins.includes(r.name) ? 'Unpin' : 'Pin to the top'" @click="togglePin(r.name)"><component :is="pins.includes(r.name) ? PinOff : Pin" :size="14" /></button><div v-if="isOpenRun(r.name)" class="ws-run-shortcuts" role="group" :aria-label="`Parts of ${r.title}`"><RouterLink v-for="destination in runDestinations" :key="destination.id" :to="runLink(r.name, destination.id)" :class="{active: openRunTab === destination.id}" :aria-current="openRunTab === destination.id ? 'page' : undefined" @click="menuOpen = false">{{ destination.label }}</RouterLink></div></div>
            <RouterLink v-if="sectionOpen('runs') && !search.trim() && runs.length > SIDEBAR_LIMIT" class="ws-show-all" to="/workspace/reports" @click="menuOpen = false"><span>All runs ({{ runs.length }})</span></RouterLink>
            <div v-if="sectionOpen('runs') && !runs.length && !search.trim() && !loaded" class="ws-side-loading" role="status" aria-label="Loading runs"><span></span><span></span></div>
            <p v-else-if="sectionOpen('runs') && !runs.length && !search.trim()" class="ws-side-empty">No saved runs yet.</p>
          </div>
        </section>
        <section v-if="searchedSkills.length" class="ws-side-section" aria-label="Matching skills"><div class="ws-section-heading">Skills</div><div class="ws-history"><RouterLink v-for="skill in searchedSkills" :key="skill.id" :to="skillLink(skill)" @click="menuOpen = false"><Shapes :size="14" /><span>{{ skill.label }}</span></RouterLink></div></section>
        <div v-if="search.trim() && !searchResultCount" class="ws-search-none" role="status"><Search :size="18" aria-hidden="true" /><b>No matches for “{{ search.trim() }}”</b><span>Try a project, chat or report name.</span><button type="button" @click="search = ''; searchBox?.focus()">Clear search</button></div>
      </div>
      <div class="ws-foot ws-nav">
        <div v-if="syncStatus" class="ws-side-alert ws-sync" :role="chatSyncState === 'offline' ? 'alert' : 'status'"><CircleAlert v-if="chatSyncState === 'offline' || chatSyncState === 'read-only'" :size="14" aria-hidden="true" /><span>{{ syncStatus }}</span><button v-if="chatSyncState === 'offline'" class="ws-retry" @click="retryChatSync">Retry</button></div>
        <p v-if="signedIn && !canEdit" class="ws-side-empty">You can view this workspace. Ask an owner for edit access.</p>
        <button v-if="spendMeter && !signedIn" class="ws-spend-meter" @click="openSettings"><Wallet class="ico" /><span>Estimated spend {{ spendMeter }}<template v-if="spend.limit"> of {{ money(spend.limit) }}</template></span></button>
        <DropdownMenuRoot v-model:open="accountMenuOpen" :modal="false">
          <DropdownMenuTrigger as-child><button class="ws-account-trigger" data-account-menu :aria-label="`Workspace menu: ${accountLabel}`"><UsersRound class="ico" /><span class="ws-foot-workspace">{{ accountLabel }}<small v-if="accountDetail">{{ accountDetail }}</small></span><ChevronsUpDown :size="14" class="ws-account-chevron" aria-hidden="true" /></button></DropdownMenuTrigger>
          <DropdownMenuPortal>
            <DropdownMenuContent class="ws-overlay ws-menu" :data-theme="theme" side="top" align="start" :side-offset="6" :collision-padding="12">
              <template v-if="cloudAccount">
                <DropdownMenuItem class="ws-menu-item" @select="goTo('/team')"><UsersRound :size="15" aria-hidden="true" />Team and workspaces</DropdownMenuItem>
                <DropdownMenuItem class="ws-menu-item" @select="goTo('/account')"><ShieldCheck :size="15" aria-hidden="true" />Your account</DropdownMenuItem>
              </template>
              <DropdownMenuItem v-else class="ws-menu-item" @select="goTo('/workspace/team')"><UsersRound :size="15" aria-hidden="true" />Workspace and team</DropdownMenuItem>
              <DropdownMenuItem class="ws-menu-item" @select="onboardingOpen = true"><ClipboardList :size="15" aria-hidden="true" />Setup checklist</DropdownMenuItem>
              <DropdownMenuItem v-if="!signedIn" class="ws-menu-item" @select="openSettings"><Settings2 :size="15" aria-hidden="true" />Settings</DropdownMenuItem>
              <DropdownMenuItem class="ws-menu-item" @select="shortcutsOpen = true"><Keyboard :size="15" aria-hidden="true" />Keyboard shortcuts</DropdownMenuItem>
              <DropdownMenuSeparator class="ws-menu-separator" />
              <DropdownMenuItem class="ws-menu-item" @select="toggleTheme"><component :is="theme === 'dark' ? Sun : Moon" :size="15" aria-hidden="true" />{{ theme === 'dark' ? 'Light appearance' : 'Dark appearance' }}</DropdownMenuItem>
              <p v-if="signedIn" class="ws-menu-note">Engine settings belong to the computer running MarketMirror. Ask whoever set it up.</p>
            </DropdownMenuContent>
          </DropdownMenuPortal>
        </DropdownMenuRoot>
      </div>
    </nav>

    <main id="ws-content" class="ws-main" :inert="isMobile && menuOpen">
      <header class="ws-top">
        <div class="ws-crumbs">
          <button ref="menuButton" class="ws-btn ws-menu-btn" aria-label="Open navigation" aria-controls="ws-navigation" :aria-expanded="menuOpen" @click="menuOpen = !menuOpen"><Menu :size="20" /></button>
          <div v-if="currentChat" class="ws-inline-title"><input :value="currentChat.title" class="ws-page-title ws-chat-title-input" aria-label="Chat name" :title="currentChat.title" maxlength="120" @change="renameInPlace(currentChat,$event)" @keydown.enter="$event.target.blur()" @keydown.esc="$event.target.value=currentChat.title; $event.target.blur()" /><span v-if="inlineRenameError" role="alert">{{ inlineRenameError }}</span></div>
          <nav v-else-if="view === 'run'" class="ws-breadcrumb" aria-label="Breadcrumb"><ol><li><RouterLink to="/workspace/reports">Reports</RouterLink></li><li aria-hidden="true" class="ws-breadcrumb-sep"><ChevronRight :size="14" /></li><li class="ws-breadcrumb-current"><span v-if="!loaded" class="ws-title-skeleton" role="status" aria-label="Loading run name"></span><b v-else class="ws-page-title" aria-current="page" :title="crumb">{{ crumb }}</b></li></ol></nav>
          <b v-else class="ws-page-title" :title="contextualTitle">{{ contextualTitle }}</b>
        </div>
        <div class="ws-top-actions"><button v-if="!signedIn" class="ws-top-settings" aria-label="Open settings" title="Settings" @click="openSettings"><Settings2 :size="17" /></button></div>
      </header>
      <div v-if="error && view !== 'dashboard' && view !== 'reports'" class="ws-error ws-page-alert" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>{{ error }}</span><button class="ws-retry" @click="refresh">Retry</button></div>
      <p v-if="finishedToast" class="ws-toast" role="status"><b>{{ finishedToast.title }}</b> finished. <RouterLink :to="runLink(finishedToast.name)" @click="finishedToast = null">Open</RouterLink><button v-if="canEnableNotifications" class="ws-retry" @click="enableRunNotifications">Enable browser notifications</button><button class="ws-retry" @click="finishedToast = null">Dismiss</button></p>

      <section class="ws-canvas">
        <WorkspaceOverview v-if="view === 'dashboard' || view === 'reports'" :runs="runs" :projects="projects" :mode="view" :provider="provider" :loading="!loaded" :error="error" :theme="theme" @refresh="refresh" @select-run="openRun" />
        <RunView v-else-if="view === 'run'" :key="route.params.run" :name="route.params.run" :theme="theme" />

        <ChatWorkspace v-else-if="view === 'chat'" :runs="runs" :provider="provider" :theme="theme" />
        <ConnectionsPage v-else-if="view === 'connectors'" :runs="runs" :theme="theme" />
        <CompareRuns v-else-if="view === 'compare'" :runs="runs" :theme="theme" />
        <TeamPanel v-else-if="view === 'team'" />
        <GuidedSetup v-else-if="view === 'start'" in-shell @settings="openSettings" />

        <div v-else-if="view === 'notfound'" class="ws-section ws-section-pad">
          <div class="ws-project-empty"><Compass :size="30" /><h1>This page does not exist</h1><p>The link may be old or mistyped. Pick up where you left off instead.</p><div class="ws-notfound-actions"><RouterLink class="ws-project-create" to="/">Go to chat</RouterLink><RouterLink class="ws-project-create" to="/workspace">Open overview</RouterLink></div></div>
        </div>

        <div v-else-if="view === 'projects'" class="ws-section ws-section-pad">
          <div class="ws-catalog-head"><div><h1>Projects</h1><p class="ws-note">Keep conversations, research and reports together.</p></div><button v-if="canEdit && projects.length" class="ws-project-create" @click="createProject"><Plus :size="16" />New project</button></div>
          <div class="ws-project-empty" v-if="projectsError" role="alert"><FolderOpen :size="30" /><h2>Projects could not load</h2><p>Check the connection and try again. Nothing was deleted.</p><button class="ws-project-create" @click="loadProjects">Retry</button></div>
          <LoadingSkeleton v-else-if="!projectsLoaded" variant="cards" :lines="2" label="Loading projects" />
          <p v-if="!projectsError && search.trim()" class="ws-note ws-filter-note" role="status">Filtered by sidebar search: “{{ search.trim() }}” <button class="ws-retry" @click="search = ''">Clear</button></p>
          <div v-if="!projectsError && filteredProjects.length" class="ws-cards"><div v-for="p in filteredProjects" :key="p.id" class="ws-project-card-wrap"><RouterLink class="ws-card ws-project-card" :to="{path:'/',query:{project:p.id}}" :title="p.description ? `${p.name}: ${p.description}` : p.name"><FolderOpen :size="23" aria-hidden="true" /><b class="ws-clamp-2">{{ p.name }}</b><span class="ws-clamp-3">{{ p.description || 'Open this project to continue your work.' }}</span></RouterLink><DropdownMenuRoot v-if="canEdit" :modal="false"><DropdownMenuTrigger as-child><button class="ws-project-archive" :aria-label="`Actions for ${p.name}`" title="Project actions"><MoreHorizontal :size="16" /></button></DropdownMenuTrigger><DropdownMenuPortal><DropdownMenuContent class="ws-overlay ws-menu" :data-theme="theme" align="end" :side-offset="4" :collision-padding="12"><DropdownMenuItem class="ws-menu-item" @select="goTo({path:'/',query:{project:p.id}})"><FolderOpen :size="15" aria-hidden="true" />Open project</DropdownMenuItem><DropdownMenuSeparator class="ws-menu-separator" /><DropdownMenuItem class="ws-menu-item ws-menu-danger" @select="archiveProject(p)"><Archive :size="15" aria-hidden="true" />Archive project</DropdownMenuItem></DropdownMenuContent></DropdownMenuPortal></DropdownMenuRoot></div></div>
          <div v-else-if="!projectsError && projects.length && search.trim()" class="ws-project-empty"><Search :size="30" /><h2>No projects match</h2><p>Nothing matches “{{ search.trim() }}”.</p><button class="ws-project-create" @click="search = ''">Clear search</button></div>
          <div v-if="projectsLoaded && !projects.length && !projectsError" class="ws-project-empty"><FolderOpen :size="30" /><h2>A space for each idea</h2><p>Start a project to organize your conversations and findings.</p><button v-if="canEdit" class="ws-project-create" @click="createProject"><Plus :size="16" />Create a project</button><p v-else class="ws-note">You can view this workspace. Ask an owner for edit access.</p></div>
        </div>

        <div v-else-if="view === 'skills'" class="ws-section ws-skills-page ws-section-pad">
          <div class="ws-catalog-head"><div><h1>Tools for every decision</h1><p class="ws-note">{{ skills.length }} skills, from product research to a real-world check. Type / in chat to find them anytime.</p></div><button v-if="canManageSkills" class="ws-project-create ws-nowrap" @click="openCustomSkill()"><Plus :size="15" aria-hidden="true" />Add skill</button></div>
          <div v-if="customSkillError" class="ws-error ws-page-alert" role="alert"><CircleAlert :size="16" aria-hidden="true" /><span>Custom skills could not load.</span><button class="ws-retry" @click="reloadCustomSkills">Retry</button></div>
          <label class="ws-catalog-search"><Search aria-hidden="true" /><input v-model="skillSearch" type="search" placeholder="Find a skill: pricing, website, forecast…" aria-label="Find a skill" /></label>
          <div class="ws-skill-navigation" role="group" aria-label="Skill categories"><button :aria-pressed="skillCategory === 'all'" @click="skillCategory = 'all'">All skills <span class="ws-skill-count">{{ skills.length }}</span></button><button v-for="group in featureGroups" :key="group" :aria-pressed="skillCategory === group" @click="skillCategory = group"><component :is="categoryIcons[group] || Shapes" :size="14" aria-hidden="true" />{{ group }}<span class="ws-skill-count">{{ skills.filter(skill => skill.group === group).length }}</span></button></div>
          <p class="ws-note ws-note-spaced">Open saved evidence, configure your workspace, or prepare a request in chat. Model-backed experiments use your configured provider.</p>
          <template v-for="(group, groupIndex) in matchingSkillGroups" :key="group"><div class="ws-skill-group-heading"><h2 class="ws-skill-group">{{ group }}</h2><p>{{ categoryDescriptions[group] }}</p></div><div class="ws-cards">
            <div v-for="s in filteredSkills.filter(skill => skill.group === group)" :key="s.id" class="ws-skill-card-wrap"><RouterLink class="ws-card ws-skill-card" :to="skillLink(s)" :style="{ '--tint': skillTints[featureGroups.indexOf(group) % skillTints.length] }">
              <span class="ws-ico"><component :is="skillIcons[s.id] || categoryIcons[group] || Shapes" :size="21" /></span><b>{{ s.label }}</b>
              <span>{{ s.description }}</span>
              <span class="ws-skill-card-footer"><span>{{ s.command }}</span><ArrowUpRight :size="15" /></span>
            </RouterLink><a v-if="s.custom && s.sourceUrl" class="ws-skill-source" :href="s.sourceUrl" target="_blank" rel="noopener noreferrer" :aria-label="`Source for ${s.label}`">Source</a><button v-if="s.custom && canManageSkills" class="ws-skill-edit" :aria-label="`Edit ${s.label}`" title="Edit skill" @click="openCustomSkill(s)"><Pencil :size="14" /></button></div>
          </div></template>
          <div v-if="!filteredSkills.length" class="ws-skill-empty"><Search :size="25" /><h2>No matching skills</h2><p>Try a broader search or choose another category.</p><button @click="skillSearch = ''; skillCategory = 'all'">Show all skills</button></div>
          <p class="ws-note">{{ 'Chat helps you plan the test and explore its evidence. Execution options depend on the selected skill.' }}</p>
        </div>


      </section>
    </main>
    <CustomSkillDialog v-model:open="customSkillOpen" :skill="customSkillEditing" :theme="theme" />
    <WorkspaceSettings v-if="view !== 'chat'" v-model:open="shellSettingsOpen" :theme="theme" @saved="onShellSettingsSaved" />
    <OnboardingDialog v-model:open="onboardingOpen" :theme="theme" :latest-run="runs[0]?.name || ''" @settings="onboardingOpen = false; openSettings()" />
    <Dialog v-model:open="shortcutsOpen">
      <DialogContent class="ws-overlay ws-shortcuts" :data-theme="theme">
        <DialogHeader><DialogTitle>Keyboard shortcuts</DialogTitle><DialogDescription>Work without the mouse.</DialogDescription></DialogHeader>
        <dl class="ws-shortcut-list"><div v-for="k in shortcuts" :key="k.what"><dt><kbd v-for="x in k.keys" :key="x">{{ x }}</kbd></dt><dd>{{ k.what }}</dd></div></dl>
      </DialogContent>
    </Dialog>
    <!-- One toaster for the shell: toast() from vue-sonner shows short confirmations such as Copied or Saved. -->
    <Toaster :theme="theme" position="bottom-right" />
  </div>
</template>

<script setup>
import { computed, defineAsyncComponent, defineComponent, h, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { LoaderCircle, MoreHorizontal, Pencil, Brain, Cpu, Database, FileText, Globe, Mail, FlaskConical, Lightbulb, Target, Image, Camera, ClipboardList, ShieldCheck, Scale, Wallet, Network, Mic, Tag, Route, Workflow, GitCompare, Layers, Clock, BookOpen, ArrowUpRight, UsersRound, Megaphone, Compass, Sparkles, LayoutDashboard, MessageSquare, ChartNoAxesCombined, FolderOpen, Shapes, Plug, Split, Plus, Search, X, ChevronDown, Settings2, Sun, Moon, Menu, Trash2, Archive, CircleAlert, ChevronRight, ChevronsUpDown, Keyboard, MessageSquareQuote, Activity, Newspaper, Map as MapIcon, PanelTop, Earth, Gauge, ScanSearch, WandSparkles } from 'lucide-vue-next'
import { DropdownMenuContent, DropdownMenuItem, DropdownMenuPortal, DropdownMenuRoot, DropdownMenuSeparator, DropdownMenuTrigger } from 'reka-ui'
import LoadingSkeleton from '../components/workspace/LoadingSkeleton.vue'
import { RUN_CARD_TABS, tabForView } from '../workspace/runCard.js'
import { runLink } from '../router/index.js'
import { featureCatalog, featureGroups, searchFeatures, loadCustomSkills, customSkillError } from '../workspace/featureCatalog'
import CustomSkillDialog from '../components/workspace/CustomSkillDialog.vue'
import CompareRuns from '../components/workspace/CompareRuns.vue'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '../components/ui/dialog'
import { Toaster } from '../components/ui/sonner'
import { Pin, PinOff } from 'lucide-vue-next'
import { pins, togglePin } from '../workspace/pins'
import { plural } from '../workspace/plural.js'
import { chatSyncError, chatSyncState, retryChatSync, syncStatusText } from '../workspace/chatSync.js'
import MarketMirrorLogo from '../components/MarketMirrorLogo.vue'
import ChatWorkspace from '../components/workspace/ChatWorkspace.vue'
import ConnectionsPage from '../components/workspace/ConnectionsPage.vue'
import WorkspaceOverview from '../components/workspace/WorkspaceOverview.vue'
import RunView from '../components/workspace/RunView.vue'
import { api, token, ensureSession } from '../workspace/api.js'
import { OFFLINE_MESSAGE, requestErrorText } from '../workspace/network.js'
import { chooseTheme, storedTheme } from '../workspace/theme.js'
import { cloudAccount } from '../workspace/cloud.js'
import { account as accountRef, canEdit, role, signedIn, teamMode } from '../workspace/account.js'
import TeamPanel from '../components/workspace/TeamPanel.vue'
import OnboardingDialog from '../components/workspace/OnboardingDialog.vue'
import WorkspaceSettings from '../components/workspace/WorkspaceSettings.vue'
const GuidedSetup = defineAsyncComponent(() => import('./Home.vue'))
import '../assets/workspace.css'
import '../assets/workspace-theme.css'
import '../assets/workspace-features.css'

const isMobile = ref(window.innerWidth <= 760)
function onResize() { isMobile.value = window.innerWidth <= 760 }
const projects = ref([])
const chats = ref([])
const customSkillOpen = ref(false), customSkillEditing = ref(null)
const canManageSkills = computed(() => !signedIn.value && (!cloudAccount.value || cloudAccount.value.workspace?.role === 'owner'))
function openCustomSkill(skill = null) { customSkillEditing.value = skill; customSkillOpen.value = true }
function reloadCustomSkills() { loadCustomSkills().catch(() => {}) }
const workingChats = ref(new Set())
function onChatStatus(event) { const {id,status} = event.detail || {}; if (typeof id !== 'string' || !id) return; const next = new Set(workingChats.value); if (status === 'working') next.add(id); else if (status === 'idle') next.delete(id); workingChats.value = next }
const editingChat = ref(''), renameTitle = ref(''), renameId = ref(''), renameError = ref('')
const currentChat = computed(() => view.value === 'chat' ? chats.value.find(chat => chat.id === route.query.chat) : null)
function openRename(chat) { renameId.value = chat.id; renameTitle.value = chat.customTitle || chat.title; renameError.value = ''; editingChat.value = chat.id; setTimeout(() => { const input = document.querySelector('[data-inline-chat-name]'); input?.focus(); input?.select() }, 30) }
function finishInlineRename() { if (!editingChat.value) return; if (!renameTitle.value.trim()) { editingChat.value = ''; return }; saveRename() }
// Change one saved chat in this browser's copy; chat sync sends it to the server.
function updateStoredChat(id, change) {
  const values = JSON.parse(localStorage.getItem('mm-conversations-v1') || '[]')
  const chat = values.find(item => item.id === id); if (!chat) throw new Error('This chat is no longer available in this browser.')
  change(chat)
  localStorage.setItem('mm-conversations-v1', JSON.stringify(values)); window.dispatchEvent(new Event('mm-chats-updated'))
}
function saveRename() {
 try {
  const title = renameTitle.value.trim(); if (!title) throw new Error('Give this chat a name.')
  updateStoredChat(renameId.value, chat => { chat.title = title; chat.customTitle = title })
  editingChat.value = ''
 } catch (err) { renameError.value = err.message }
}
function toggleChatPin(chat) {
  if (editingChat.value === chat.id) editingChat.value = ''
  try { updateStoredChat(chat.id, item => { item.pinned = !item.pinned; item.updated = Date.now() }) }
  catch (err) { error.value = err.message }
}
const inlineRenameError = ref('')
function renameInPlace(chat,event) {
 const title = event.target.value.trim(); inlineRenameError.value = ''
 if (!title) { event.target.value = chat.title; return }
 renameId.value = chat.id; renameTitle.value = title; saveRename()
 if (renameError.value) { inlineRenameError.value = renameError.value; event.target.value = chat.title }
}
function loadChats() { try { const data = JSON.parse(localStorage.getItem('mm-conversations-v1') || '[]'); chats.value = Array.isArray(data) ? data : [] } catch { chats.value = [] } }
const filteredChats = computed(() => chats.value.filter(c => String(c.title).toLowerCase().includes(search.value.trim().toLowerCase())))
const filteredProjects = computed(() => projects.value.filter(p => String(p.name).toLowerCase().includes(search.value.trim().toLowerCase())))
const searchResultCount = computed(() => filteredProjects.value.length + filteredChats.value.length + filteredRuns.value.length + searchedSkills.value.length)
const route = useRoute()
const router = useRouter()
const skillSearch = ref(''), skillCategory = ref('all')
const filteredSkills = computed(() => searchFeatures(skillSearch.value).filter(skill => skillCategory.value === 'all' || skill.group === skillCategory.value))
function openRun(name) { router.push(runLink(name)) }
const runs = ref([]), root = ref('mirofish_runs'), error = ref(''), projectsError = ref(''), search = ref(''), idea = ref(''), copied = ref('')
const projectsLoaded = ref(false)
const provider = ref({ configured: false, models: [] }), menuOpen = ref(false), searchBox = ref(null)
const menuButton = ref(null), newChatButton = ref(null), accountMenuOpen = ref(false)

// Sidebar lists: the first few of each, with a way to see the rest.
const SIDEBAR_LIMIT = 5
const showAllChats = ref(false)
const SECTIONS_KEY = 'mm-sidebar-sections'
function readSections() { try { const value = JSON.parse(localStorage.getItem(SECTIONS_KEY) || '{}'); return value && typeof value === 'object' ? value : {} } catch { return {} } }
const collapsed = ref({ runs: true, ...readSections() })
function sectionOpen(name) { return !!search.value.trim() || !collapsed.value[name] }
function toggleSection(name) {
  if (search.value.trim()) return
  collapsed.value = { ...collapsed.value, [name]: !collapsed.value[name] }
  try { localStorage.setItem(SECTIONS_KEY, JSON.stringify(collapsed.value)) } catch { /* this page only */ }
}
const withCurrent = (list, all, isCurrent) => { const shown = list.slice(0, SIDEBAR_LIMIT); const current = all.find(isCurrent); return current && !shown.includes(current) ? [...shown, current] : shown }
const pinnedChats = computed(() => chats.value.filter(c => c.pinned))
const unpinnedChats = computed(() => chats.value.filter(c => !c.pinned))
const shownChats = computed(() => search.value.trim() ? filteredChats.value : showAllChats.value ? unpinnedChats.value : withCurrent(unpinnedChats.value, unpinnedChats.value, c => c.id === route.query.chat))
const shownProjects = computed(() => search.value.trim() ? filteredProjects.value : withCurrent(projects.value, projects.value, p => p.id === route.query.project))
const shownRuns = computed(() => search.value.trim() ? filteredRuns.value : withCurrent(runs.value, runs.value, r => isOpenRun(r.name)))
// A collapsed Saved runs list still shows the open run and its parts.
const visibleRuns = computed(() => sectionOpen('runs') ? shownRuns.value : runs.value.filter(r => isOpenRun(r.name)))
const chatLink = (c) => ({ path: '/', query: { chat: c.id, ...(c.project ? { project: c.project } : {}) } })
function isOpenRun(name) { return route.params.run === name || currentChat.value?.run === name }
// The run card tab shown last in this chat, so the sidebar can mark it (#676).
const openRunTab = computed(() => {
  if (view.value === 'run') return ''
  const card = [...(currentChat.value?.messages || [])].reverse().find(m => m?.run_card?.run === currentChat.value?.run)?.run_card
  return card ? tabForView(card.tab) : ''
})

function closeDrawer() { menuOpen.value = false }
function drawerItems() {
  return [...document.querySelectorAll('#ws-navigation a[href], #ws-navigation button:not([disabled])')].filter(el => el.offsetParent !== null)
}
function trapDrawerFocus(event) {
  if (!isMobile.value || !menuOpen.value || event.key !== 'Tab') return
  const items = drawerItems()
  if (!items.length) return
  const index = items.indexOf(document.activeElement)
  if (event.shiftKey && index <= 0) { event.preventDefault(); items[items.length - 1].focus() }
  else if (!event.shiftKey && index === items.length - 1) { event.preventDefault(); items[0].focus() }
}
// Opening the drawer puts focus on its first action, not the logo; closing returns it to the menu button.
watch(menuOpen, (open) => {
  if (!isMobile.value) return
  if (open) nextTick(() => (newChatButton.value || searchBox.value)?.focus())
  else nextTick(() => menuButton.value?.focus())
})
const hasToken = ref(true), loaded = ref(false)
const systemTheme = window.matchMedia?.('(prefers-color-scheme: dark)')
const theme = ref(chooseTheme(storedTheme(), systemTheme?.matches))
function onSystemTheme(event) {
  if (storedTheme()) return
  theme.value = chooseTheme(null, event.matches)
}

const view = computed(() => (route.name === 'NotFound' ? 'notfound' : route.name === 'Start' || route.name === 'Workflow' ? 'start' : route.params.run ? 'run' : route.params.page || (route.path === '/' ? 'chat' : 'dashboard')))
// Readable run name for the top bar. Mirrors WP4's runHeading() in workspace/runCard.js: a saved title
// that is only a folder name (csca_mirofish_seed) gives way to the first sentence of the brief, then to
// the folder name with spaces. Switch to runHeading() once that helper is on main.
const identifierLike = (v) => /^[\w.-]+$/.test(v) && /[_.-]/.test(v)
const firstSentence = (v) => String(v || '').trim().split(/(?<=[.!?:])\s|\n/)[0].trim()
const runBriefs = ref({})
function runHeadingTitle(name) {
  const run = runs.value.find((r) => r.name === name)
  const detail = runBriefs.value[name] || {}
  const saved = [run?.title, detail.project_name, detail.report_title].map((v) => String(v || '').trim()).filter(Boolean)
  const readable = saved.find((v) => !identifierLike(v))
  if (readable) return readable
  const brief = firstSentence(detail.simulation_requirement)
  if (brief) return brief.length <= 90 ? brief : `${brief.slice(0, 90).replace(/\s+\S*$/, '').replace(/[\s,:;(-]+$/, '')}…`
  return String(saved[0] || name || '').replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim().replace(/^./, (c) => c.toUpperCase())
}
// Only a run whose saved title is a folder name needs its brief; fetch it once.
watch(() => [route.params.run, runs.value.length], async ([name]) => {
  if (!name || runBriefs.value[name]) return
  const run = runs.value.find((r) => r.name === name)
  if (!run || !identifierLike(String(run.title || name))) return
  try { const detail = await api(`/api/runs/${encodeURIComponent(name)}`); runBriefs.value = { ...runBriefs.value, [name]: detail?.summary || {} } } catch { runBriefs.value = { ...runBriefs.value, [name]: {} } }
}, { immediate: true })
const crumb = computed(() => (view.value === 'run' ? runHeadingTitle(route.params.run)
  : { dashboard: 'Overview', team: 'Workspace and team', chat: 'Chat', reports: 'Reports', projects: 'Projects', skills: 'Skills', connectors: 'Connections', compare: 'Compare', start: 'Guided setup', notfound: 'Page not found' }[view.value] || 'Chat'))
const pinnedRuns = computed(() => pins.value.map((name) => runs.value.find((r) => r.name === name)).filter(Boolean))
const shortcutsOpen = ref(false)
// Plain words in the sidebar; the technical reason stays out of the way.
const syncStatus = computed(() => chatSyncState.value === 'offline' ? 'Chats could not reach the server. They are saved in this browser.' : syncStatusText(chatSyncState.value, chatSyncError.value))
const accountLabel = computed(() => cloudAccount.value ? (cloudAccount.value.account?.name || cloudAccount.value.account?.email || 'Your account') : signedIn.value ? (accountState.value.workspace?.name || 'Workspace') : 'Workspace & team')
const accountDetail = computed(() => signedIn.value ? `${accountState.value.account?.email || ''} · ${role.value}` : '')
async function goTo(to) { menuOpen.value = false; if (typeof to === 'string' && /^\/(team|account)\b/.test(to) && cloudAccount.value) { location.href = to; return } await router.push(to) }
// One row menu for a chat: pin, rename, move, delete (#571).
const ChatRowMenu = defineComponent({
  props: { chat: { type: Object, required: true } },
  setup(p) {
    const item = (icon, label, onSelect, cls = '') => h(DropdownMenuItem, { class: `ws-menu-item ${cls}`, onSelect }, () => [h(icon, { size: 15, 'aria-hidden': 'true' }), label])
    return () => h(DropdownMenuRoot, { modal: false }, () => [
      h(DropdownMenuTrigger, { asChild: true }, () => h('button', { class: 'ws-chat-move', 'data-chat-menu': p.chat.id, 'aria-label': `Actions for ${p.chat.title}`, title: 'Chat actions' }, [h(MoreHorizontal, { size: 15, 'aria-hidden': 'true' })])),
      h(DropdownMenuPortal, null, () => h(DropdownMenuContent, { class: 'ws-overlay ws-menu', 'data-theme': theme.value, align: 'end', sideOffset: 4, collisionPadding: 12 }, () => [
        item(p.chat.pinned ? PinOff : Pin, p.chat.pinned ? 'Unpin chat' : 'Pin to top', () => toggleChatPin(p.chat)),
        item(Pencil, 'Rename chat', () => openRename(p.chat)),
        item(FolderOpen, 'Move to project', () => moveChat(p.chat.id)),
        h(DropdownMenuSeparator, { class: 'ws-menu-separator' }),
        item(Trash2, 'Delete chat', () => deleteChat(p.chat), 'ws-menu-danger')
      ]))
    ])
  }
})
const spend = ref({ spent: 0, limit: 0 })
const money = (value) => new Intl.NumberFormat(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 2 }).format(value || 0)
const spendMeter = computed(() => {
  const spent = Number(spend.value.spent) || 0
  const limit = Number(spend.value.limit) || 0
  if (!spent && !limit) return ''
  return money(spent)
})
async function loadSpend() {
  try {
    const settings = await api('/api/workspace/settings')
    spend.value = {
      spent: Number(settings.spending?.process_spent_usd) || 0,
      limit: Number(settings.spending?.process_limit_usd) || 0,
    }
  } catch { /* the meter is optional */ }
}
const finishedToast = ref(null)
const notificationsAvailable = ref(typeof Notification !== 'undefined' && Notification.permission === 'default')
const canEnableNotifications = computed(() => notificationsAvailable.value && !runNotificationsOn())
function runNotificationsOn() { try { return localStorage.getItem('mm-run-notify') === '1' } catch { return false } }
function onRunFinished(event) {
  const detail = event.detail || {}
  finishedToast.value = detail
  if (document.hidden) document.title = `● ${document.title.replace(/^● /, '')}`
  if (runNotificationsOn() && typeof Notification !== 'undefined' && Notification.permission === 'granted') {
    new Notification(`${detail.title || 'A run'} finished`, { body: 'Open MarketMirror to see the result.' })
  }
}
async function enableRunNotifications() {
  if (typeof Notification === 'undefined') return
  const permission = await Notification.requestPermission()
  notificationsAvailable.value = permission === 'default'
  if (permission === 'granted') { try { localStorage.setItem('mm-run-notify', '1') } catch { /* this tab only */ } }
}
const isMac = /Mac|iPhone|iPad/.test(navigator.platform || '')
const shortcuts = [
  { keys: [isMac ? '⌘' : 'Ctrl', 'K'], what: 'Search projects, chats, runs and skills' },
  { keys: ['Enter'], what: 'Send a message (Shift Enter for a new line)' },
  { keys: ['/'], what: 'Find a skill from the chat box' },
  { keys: ['Alt', '1–4'], what: 'On a run page: switch between Results, Person, Report agent and Focus group' },
  { keys: ['↑', '↓'], what: 'Move through suggestions' },
  { keys: ['N'], what: 'Start a new chat' },
  { keys: ['G', 'then O / R / S'], what: 'Jump to Overview, Reports or Skills' },
  { keys: ['?'], what: 'Show these shortcuts' },
  { keys: ['Esc'], what: 'Close a menu or dialog' }
]
const contextualTitle = computed(() => view.value === 'chat' ? (currentChat.value?.title || projects.value.find(p => p.id === route.query.project)?.name || 'New conversation') : crumb.value)
// Keep the browser tab and history entry named after the page, chat or run, so
// several open tabs are distinguishable and a rename shows up at once.
watch(contextualTitle, (title) => {
  document.title = title ? `${title} · MarketMirror` : 'MarketMirror'
}, { immediate: true })
const greeting = computed(() => {
  const hr = new Date().getHours()
  return hr < 12 ? 'Good morning' : hr < 18 ? 'Good afternoon' : 'Good evening'
})
const filteredRuns = computed(() => {
  const q = search.value.trim().toLowerCase()
  return q ? runs.value.filter((r) => `${r.title} ${r.name}`.toLowerCase().includes(q)) : runs.value
})
const runsNote = computed(() => (!hasToken.value ? 'Connect your local session to open saved runs.' : !loaded.value ? 'Loading runs…' : 'No saved runs yet. Run a market test, then it shows up here.'))
const providerLine = computed(() => (provider.value.configured ? provider.value.models?.[0]?.model || 'Model connected' : 'No model connected'))
const settingsLink = computed(() => `/setup#t=${encodeURIComponent(token())}`)

const skills = featureCatalog
const skillTints = ['var(--tint-1)', 'var(--tint-2)', 'var(--tint-3)', 'var(--tint-4)', 'var(--tint-5)', 'var(--tint-6)']
// Same ids and labels as the run card's tabs (#676).
const runDestinations = RUN_CARD_TABS.filter(tab => !['landing', 'brain'].includes(tab.id))
const matchingSkillGroups = computed(() => featureGroups.filter(group => filteredSkills.value.some(skill => skill.group === group)))
const searchedSkills = computed(() => search.value.trim() ? searchFeatures(search.value) : [])
const categoryIcons = { Workspace: FolderOpen, 'Show in chat': MessageSquare, 'Buyer research': UsersRound, Advertising: Megaphone, Strategy: Compass, 'Go to market': Sparkles, Validation: ChartNoAxesCombined, 'Custom skills': WandSparkles }
const categoryDescriptions = { 'Show in chat': 'Every page and panel of the app, opened inline in the chat. Free: read from saved files, no model call.', Workspace: 'Your projects, saved evidence, and configuration.', 'Buyer research': 'Understand audiences through source evidence and simulated conversations.', Advertising: 'Explore creative performance and compare alternatives.', Strategy: 'Prepare campaigns and tests around a clear decision.', 'Go to market': 'Work through positioning, sales, pricing, and buyer journeys.', Validation: 'Check simulated conclusions against real outcomes.', 'Custom skills': 'Reusable instructions saved by this workspace.' }
const skillIcons = {
 people: UsersRound, responses: MessageSquareQuote, results: ChartNoAxesCombined, activity: Activity, feed: Newspaper, map: MapIcon, landing: PanelTop, brain: Brain, dashboard: LayoutDashboard, 'dashboard-map': Earth, insights: Gauge, projects: FolderOpen, skills: Shapes,
 'new-experiment': FlaskConical, analyze: ScanSearch, 'open-settings': Settings2, connect: Plug, 'compare-models': Cpu,
 project: FolderOpen, runs: Layers, settings: Settings2, models: Cpu, connectors: Plug, search: Search, health: ShieldCheck, report: FileText, simulation: Workflow,
 'seed-check': BookOpen, 'market-test': FlaskConical, research: Search, intake: Database, analytics: ChartNoAxesCombined, personas: UsersRound, ask: MessageSquare, 'focus-group': UsersRound, survey: ClipboardList, questionnaire: ClipboardList, 'choice-test': Scale, context: Brain, thoughts: Brain,
 'ads-import': Megaphone, actuals: Database, 'ad-patterns': Image, 'creative-check': Camera, 'feed-test': Layers, ideas: Lightbulb, captions: FileText, backtest: GitCompare,
 campaign: Target, test: FlaskConical, website: Globe, email: Mail, pitch: Mic, panel: UsersRound, objections: MessageSquare,
 committee: Network, creative: Image, battlecard: ShieldCheck, journey: Route, pricing: Tag, competitors: GitCompare, teardown: Globe, roleplay: Mic, whatif: Split, personalize: Target, geo: Globe, voc: MessageSquare, cascade: Network, 'gtm-suite': Compass,
 predict: ChartNoAxesCombined, forecast: Clock, study: Layers, calibrate: Scale, holdout: Split, split: Split, benchmark: Scale, compare: GitCompare, spend: Wallet,
}
function skillLink(skill) { return { path: '/', query: skill.custom ? { skill: skill.skillId } : skill.view ? { open: skill.id } : skill.action ? { action: skill.action } : { prompt: skill.prompt } } }
async function archiveProject(project) {
  if (!confirm(`Archive “${project.name}”? It leaves the sidebar and the Projects page.`)) return
  try {
    await api(`/api/workspace/projects/${encodeURIComponent(project.id)}`, { method: 'DELETE' })
  } catch (e) {
    error.value = e.message
    return
  }
  projects.value = projects.value.filter(item => item.id !== project.id)
  if (route.query.project === project.id) router.push('/')
  window.dispatchEvent(new Event('mm-projects-updated'))
}
async function deleteChat(chat) {
  if (!confirm(`Delete “${chat.title}”? This cannot be undone.`)) return
  try {
    await api(`/api/workspace/chats/${encodeURIComponent(chat.id)}`, { method: 'DELETE' })
  } catch (e) {
    error.value = e.message
    return
  }
  chats.value = chats.value.filter(item => item.id !== chat.id)
  try { localStorage.setItem('mm-conversations-v1', JSON.stringify(chats.value)) } catch { /* the server copy is gone */ }
  window.dispatchEvent(new Event('mm-chats-updated'))
  if (route.query.chat === chat.id) router.push('/')
}
async function moveChat(chatId) {
  menuOpen.value = false
  const chat = chats.value.find(item => item.id === chatId)
  if (view.value !== 'chat') await router.push({ path: '/', query: { chat: chatId, ...(chat?.project ? { project: chat.project } : {}) } })
  await nextTick()
  window.dispatchEvent(new CustomEvent('mm-move-chat', { detail: { chatId } }))
}

watch(theme, (value) => { document.documentElement.dataset.theme = value }, { immediate: true })
function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  if (signedIn.value) api('/api/workspace/preferences', { method: 'PUT', body: { user: { theme: theme.value } } }).catch(() => {})
  try {
    localStorage.setItem('mm-theme', theme.value)
  } catch {
    /* the theme still changes for this page */
  }
}

async function newChat() {
  menuOpen.value = false
  await router.push({ path: '/', query: { new: String(Date.now()) } })
}
async function openChatAction(event) {
  menuOpen.value = false
  if (view.value !== 'chat') await router.push('/')
  await nextTick()
  window.dispatchEvent(new CustomEvent(event))
}
function createProject() { openChatAction('mm-create-project') }
// Settings open in place on every page; the chat keeps its own copy of the dialog.
const shellSettingsOpen = ref(false)
function openSettings() { if (view.value === 'chat') { openChatAction('mm-open-settings'); return } menuOpen.value = false; shellSettingsOpen.value = true }
function onShellSettingsSaved() { window.dispatchEvent(new Event('mm-provider-changed')); loadSpend() }
const accountState = computed(() => accountRef.value)
const onboardingOpen = ref(false)
async function loadOnboarding() {
  if (cloudAccount.value || (teamMode.value && !signedIn.value)) return
  try {
    const state = await api('/api/workspace/onboarding')
    if (!state.steps?.dismissed) onboardingOpen.value = true
  } catch { /* an older backend has no onboarding; the app works without it */ }
}
async function loadUserTheme() {
  if (!signedIn.value) return
  try { const prefs = await api('/api/workspace/preferences'); if (prefs.user?.theme) { theme.value = prefs.user.theme; localStorage.setItem('mm-theme', theme.value) } } catch { /* keep this browser's choice */ }
}
function onAccountChanged() { loadChats(); refresh(); loadOnboarding(); loadUserTheme() }
async function loadProjects() {
  if (!token() && !signedIn.value) { projectsLoaded.value = true; return }
  try { const data = await api('/api/workspace/projects'); projects.value = Array.isArray(data) ? data : []; projectsError.value = '' } catch { projectsError.value = 'Projects could not load.' } finally { projectsLoaded.value = true }
}
function searchResults() {
  return [...document.querySelectorAll('.ws-side-scroll a[href], .ws-side-scroll .ws-history button, .ws-side-scroll .ws-skill-card')]
}
function onSearchKeydown(event) {
  if (event.key !== 'ArrowDown') return
  const items = searchResults()
  if (!items.length) return
  event.preventDefault()
  items[0].focus()
}
function onResultsKeydown(event) {
  if (!search.value.trim() || !['ArrowDown', 'ArrowUp', 'Escape'].includes(event.key)) return
  if (event.key === 'Escape') {
    event.preventDefault()
    searchBox.value?.focus()
    return
  }
  const items = searchResults()
  const index = items.indexOf(document.activeElement)
  if (!items.length) return
  event.preventDefault()
  const step = event.key === 'ArrowDown' ? 1 : -1
  const next = index < 0 ? items[0] : items[Math.min(items.length - 1, Math.max(0, index + step))]
  next?.focus()
}
let gPressedAt = 0
function onSlash(e) {
  if (e.key === 'Escape') { menuOpen.value = false; gPressedAt = 0 }
  const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName) || document.activeElement?.isContentEditable
  const dialogOpen = Boolean(document.querySelector('[role="dialog"]'))
  if (!typing && !dialogOpen && !e.metaKey && !e.ctrlKey && !e.altKey) {
    const key = e.key.toLowerCase()
    if (key === 'g') { gPressedAt = Date.now(); return }
    if (Date.now() - gPressedAt < 1500) {
      const target = { o: '/workspace', r: '/workspace/reports', s: '/workspace/skills' }[key]
      if (target) {
        e.preventDefault()
        gPressedAt = 0
        router.push(target)
        return
      }
    }
    if (key === 'n') {
      e.preventDefault()
      newChat()
      return
    }
  }
  if (!typing && e.key === '?') {
    e.preventDefault()
    shortcutsOpen.value = true
    return
  }
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    menuOpen.value = true
    nextTick(() => searchBox.value?.focus())
  }
}

let refreshTimer
const refreshing = ref(false)
async function refresh() {
  if (refreshing.value) return
  refreshing.value = true
  try {
    await ensureSession()
    hasToken.value = true
    const [list, meta] = await Promise.all([api('/api/runs'), api('/api/workflows/meta').catch(() => null)])
    runs.value = Array.isArray(list.runs) ? list.runs : []
    root.value = String(list.root || 'mirofish_runs').split('/').slice(-1)[0]
    if (meta?.provider) provider.value = meta.provider
    error.value = ''
    loadProjects()
  } catch (e) {
    error.value = requestErrorText(e)
  } finally {
    loaded.value = true
    refreshing.value = false
  }
}
function onOffline() { error.value = OFFLINE_MESSAGE }
function onOnline() { refresh() }
function refreshVisible() { if (!document.hidden) { document.title = document.title.replace(/^● /, ''); refresh() } }
onMounted(() => {
  systemTheme?.addEventListener?.('change', onSystemTheme)
  loadChats()
  window.addEventListener('mm-chats-updated', loadChats)
  window.addEventListener('mm-chats-loaded', loadChats)
  window.addEventListener('mm-chat-status', onChatStatus)
  window.addEventListener('mm-projects-updated', loadProjects)
  window.addEventListener('mm-provider-changed', refresh)
  window.addEventListener('mm-runs-updated', refresh)
  document.addEventListener('keydown', onSlash)
  window.addEventListener('resize', onResize)
  document.addEventListener('visibilitychange', refreshVisible)
  window.addEventListener('mm-account-changed', onAccountChanged)
  window.addEventListener('mm-workspace-renamed', onAccountChanged)
  window.addEventListener('offline', onOffline)
  window.addEventListener('online', onOnline)
  window.addEventListener('mm-run-finished', onRunFinished)
  refresh()
  loadSpend()
  loadOnboarding()
  loadUserTheme()
  refreshTimer = setInterval(refreshVisible, 15000)
})
onUnmounted(() => {
  // The theme on <html> is for portalled workspace overlays; pages outside the shell start without it.
  delete document.documentElement.dataset.theme
  systemTheme?.removeEventListener?.('change', onSystemTheme)
  window.removeEventListener('mm-account-changed', onAccountChanged)
  window.removeEventListener('mm-workspace-renamed', onAccountChanged)
  window.removeEventListener('offline', onOffline)
  window.removeEventListener('online', onOnline)
  window.removeEventListener('mm-runs-updated', refresh)
  window.removeEventListener('mm-run-finished', onRunFinished)
  window.removeEventListener('mm-chats-updated', loadChats)
  window.removeEventListener('mm-chats-loaded', loadChats)
  window.removeEventListener('mm-chat-status', onChatStatus)
  window.removeEventListener('mm-projects-updated', loadProjects)
  window.removeEventListener('mm-provider-changed', refresh)
  document.removeEventListener('keydown', onSlash)
  window.removeEventListener('resize', onResize)
  document.removeEventListener('visibilitychange', refreshVisible)
  clearInterval(refreshTimer)
})

const RunCard = defineComponent({
  props: { run: { type: Object, required: true } },
  setup(p) {
    const when = (x) => {
      try {
        return new Date(x).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })
      } catch {
        return ''
      }
    }
    return () => h(RouterLink, { to: runLink(p.run.name), class: 'ws-card', style: { '--tint': 'var(--accent-2)' } }, () => [
      h('span', { class: 'ws-ico' }, '▦'),
      p.run.decision ? h('span', { class: `ws-tag pill ${String(p.run.decision).toLowerCase().replace(' ', '-')}` }, String(p.run.decision).toUpperCase()) : null,
      h('b', p.run.title),
      h('span', [p.run.people ? `${p.run.people} simulated people · ` : '', when(p.run.updated_at || p.run.mtime * 1000)].join(''))
    ])
  }
})
</script>

<style>
.ws-skill-card-wrap{position:relative;min-width:0}.ws-skill-card-wrap>.ws-skill-card{height:100%}.ws-skill-edit{position:absolute;right:17px;top:21px;display:grid;place-items:center;width:28px;height:28px;border:0;border-radius:7px;background:transparent;color:var(--muted);cursor:pointer}.ws-skill-edit:hover{background:var(--panel-2);color:var(--text)}.ws-skill-source{position:absolute;right:52px;top:27px;font-size:10px;color:var(--muted)!important;text-decoration:underline!important}
.ws-skill-card-footer>span{min-width:0;max-width:calc(100% - 24px);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ws-current-chat-dot{display:inline-block;width:5px;height:5px;border-radius:50%;background:var(--text);margin-left:auto;flex-shrink:0}.ws-chat-working{margin-left:auto;flex-shrink:0;animation:ws-chat-working 1s linear infinite}@keyframes ws-chat-working{to{transform:rotate(360deg)}}@media(prefers-reduced-motion:reduce){.ws-chat-working{animation:none}}
.ws-chat-action-menu{width:180px!important;padding:5px!important;border-radius:12px!important;border-color:var(--line)!important;background:var(--panel)!important;color:var(--text)!important}.ws-chat-action-menu button{display:flex;align-items:center;gap:9px;width:100%;padding:10px;border:0;border-radius:8px;background:none;color:inherit;text-align:left;font:inherit;font-size:12px;cursor:pointer}.ws-chat-action-menu button:hover{background:var(--panel-2)}.ws-chat-action-menu .ws-chat-delete{color:var(--no)}.ws-rename-title{display:flex;align-items:center;gap:8px;min-width:0;padding:0;border:0;background:none;color:var(--text);font:inherit;font-weight:550;cursor:pointer}.ws-rename-title>span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ws-rename-title>svg{flex-shrink:0;color:var(--muted);opacity:.65}.ws-rename-dialog{width:min(440px,calc(100vw - 32px))!important;border-color:var(--line)!important;border-radius:21px!important;background:var(--panel)!important;color:var(--text)!important}.ws-rename-dialog [data-slot=dialog-description]{font-size:12px;line-height:1.7;color:var(--muted)}.ws-rename-dialog form{display:grid;gap:18px}.ws-rename-dialog label{display:grid;gap:8px;font-size:12px}.ws-rename-dialog input{padding:11px 12px;border:1px solid var(--line);border-radius:9px;background:var(--panel-2);color:var(--text);font:inherit}.ws-rename-dialog form>div{display:flex;justify-content:flex-end;gap:9px}.ws-rename-dialog button[type=submit]{background:var(--accent);color:white}.ws-rename-dialog form>p{color:var(--no);font-size:12px}
.ws-skills-page{max-width:1320px;margin-inline:auto}.ws-skill-navigation{display:flex;flex-wrap:wrap;gap:7px;margin:0 0 20px}.ws-skill-navigation button{display:inline-flex;align-items:center;justify-content:center;gap:7px;min-height:36px;padding:7px 11px;border:1px solid var(--line);border-radius:8px;background:var(--panel);color:var(--muted);font:inherit;font-size:12px;cursor:pointer;white-space:nowrap}.ws-skill-navigation button[aria-pressed=true]{color:var(--text);border-color:color-mix(in srgb,var(--accent) 50%,var(--line));background:var(--accent-2)}.ws-skill-navigation button>span{font-size:12px}.ws-skill-group-heading{margin-top:28px;margin-bottom:16px}.ws-skill-group-heading>.ws-skill-group{margin:0 0 6px;font-size:16px}.ws-skill-group-heading>p{font-size:12px;line-height:1.7;color:var(--muted)}.ws-skills-page .ws-skill-card{display:flex;flex-direction:column;min-height:210px;padding:22px;border-radius:16px;gap:10px}.ws-skills-page .ws-skill-card>.ws-ico{width:39px;height:39px;border-radius:11px;margin-bottom:4px;background:var(--tint);color:var(--text)}.ws-skills-page .ws-skill-card>b{font-size:13px;line-height:1.5}.ws-skills-page .ws-skill-card>span:not(.ws-ico):not(.ws-skill-card-footer){font-size:12px;line-height:1.7;color:var(--muted)}.ws-skill-card-footer{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-top:auto;padding-top:12px;color:var(--muted);font-size:10px}.ws-skill-empty{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;min-height:220px;border:1px dashed var(--line);border-radius:16px;color:var(--muted);text-align:center;padding:25px}.ws-skill-empty h2{font-size:16px;color:var(--text);font-weight:550}.ws-skill-empty p{font-size:12px}.ws-skill-empty button{padding:8px 12px;background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px;font-size:11px;cursor:pointer}@media(max-width:600px){.ws-skill-navigation{gap:6px}.ws-skill-navigation button{padding:7px 9px}.ws-skills-page .ws-skill-card{min-height:190px;padding:19px}.ws-skill-group-heading>p{font-size:11px}}
.ws-chat-row{display:flex;align-items:center;gap:2px;min-width:0}.ws-chat-row>a{flex:1;min-width:0}.ws-chat-move{display:grid;place-items:center;flex-shrink:0;width:25px;height:28px;border:0;border-radius:6px;background:transparent;color:var(--muted);cursor:pointer}.ws-chat-move:hover,.ws-chat-move:focus-visible{background:var(--panel-2);color:var(--text)}.ws-run-shortcuts{margin:2px 0 8px 21px;padding-left:9px;border-left:1px solid var(--line)}.ws-run-shortcuts>a{min-height:29px!important;padding:5px 9px!important;font-size:10px!important}.ws-skill-group{font-size:15px;font-weight:550;letter-spacing:-.2px;margin:25px 0 14px}.ws-skill-card .ws-ico{display:grid;place-items:center}.ws-skill-card>.ws-note{font-size:10px!important}
/* Sidebar sections: a toggle per list, the first few rows, then a way to the rest. */
.ws .ws-side .ws-section-heading>.ws-section-toggle{display:flex;align-items:center;gap:6px;width:auto;height:28px;flex:0 1 auto;min-width:0;white-space:nowrap;margin-left:-6px;padding:0 6px;border-radius:6px;font:inherit;font-size:11px;font-weight:600;color:inherit}
.ws .ws-side .ws-section-heading>.ws-section-toggle svg{transition:transform 150ms}
.ws .ws-side .ws-section-heading>.ws-section-toggle[aria-expanded=false] svg{transform:rotate(-90deg)}
.ws .ws-history .ws-show-all{display:flex;align-items:center;width:100%;min-height:32px;padding:6px 10px;border:0;border-radius:8px;background:transparent;color:var(--muted);font:inherit;font-size:12px;text-align:left;text-decoration:none;cursor:pointer}
.ws .ws-history .ws-show-all:hover{background:var(--panel);color:var(--text)}
.ws .ws-side-alert{display:flex;flex-wrap:wrap;align-items:flex-start;gap:6px 8px;margin:6px 4px;padding:8px 10px;border:1px solid color-mix(in srgb,var(--no) 35%,var(--line));border-radius:8px;background:color-mix(in srgb,var(--no) 7%,var(--panel));color:var(--text);font-size:12px;line-height:18px}
.ws .ws-side-alert>svg{flex-shrink:0;margin-top:2px;color:var(--no)}
.ws .ws-side-alert>span{flex:1;min-width:0}
.ws .ws-side-alert .ws-retry,.ws .ws-foot .ws-side-alert .ws-retry{display:inline-flex;align-items:center;width:auto;margin:0;min-height:28px;padding:2px 10px;border:1px solid var(--line);border-radius:6px;background:var(--panel);color:var(--text);font:inherit;font-size:12px;cursor:pointer}
.ws .ws-sync:not([role=alert]){border-color:var(--line);background:transparent}.ws .ws-sync:not([role=alert])>svg{color:var(--muted)}
.ws .ws-side-loading{display:grid;gap:8px;padding:8px 10px}.ws .ws-side-loading span{display:block;height:10px;border-radius:5px;background:color-mix(in srgb,var(--muted) 18%,transparent)}.ws .ws-side-loading span+span{width:70%}
.ws .ws-brand-row{display:flex;align-items:flex-start;justify-content:space-between;gap:8px}.ws .ws-brand-row .ws-brand{flex:1;min-width:0}
.ws .ws-drawer-close{display:grid;place-items:center;flex-shrink:0;width:44px;height:44px;margin-top:-7px;border:0;border-radius:10px;background:transparent;color:var(--muted);cursor:pointer}.ws .ws-drawer-close:hover{background:var(--panel);color:var(--text)}
.ws .ws-foot .ws-account-trigger{display:flex;align-items:center;gap:9px;width:100%;text-align:left}.ws .ws-account-trigger .ws-foot-workspace{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.ws .ws-account-trigger .ws-account-chevron{flex-shrink:0;color:var(--muted)}
.ws .ws-account-trigger[data-state=open]{background:var(--panel)}
/* Top bar: breadcrumb on run pages, a quiet placeholder while the run name loads. */
.ws .ws-breadcrumb{min-width:0}.ws .ws-breadcrumb ol{display:flex;align-items:center;gap:4px;min-width:0;margin:0;padding:0;list-style:none}
.ws .ws-breadcrumb li{display:flex;align-items:center;min-width:0}.ws .ws-breadcrumb li:first-child,.ws .ws-breadcrumb-sep{flex-shrink:0}
.ws .ws-breadcrumb a{padding:4px 6px;margin-left:-6px;border-radius:6px;color:var(--muted);font-size:13px;text-decoration:none}.ws .ws-breadcrumb a:hover{background:var(--panel);color:var(--text)}
.ws .ws-breadcrumb-sep{color:var(--muted)}.ws .ws-breadcrumb .ws-page-title{display:block;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ws .ws-title-skeleton{display:block;width:180px;max-width:40vw;height:12px;border-radius:6px;background:color-mix(in srgb,var(--muted) 20%,transparent)}
.ws .ws-crumbs>.ws-page-title{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ws .ws-page-alert{display:flex;align-items:center;flex-wrap:wrap;gap:8px}.ws .ws-page-alert>span{flex:1;min-width:0}
.ws .ws-clamp-2,.ws .ws-clamp-3{display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden}.ws .ws-clamp-2{-webkit-line-clamp:2}.ws .ws-clamp-3{-webkit-line-clamp:3}
.ws .ws-project-card>b{overflow-wrap:anywhere}
.ws .ws-nowrap{white-space:nowrap;flex-shrink:0}
.ws .ws-skill-navigation button>.ws-skill-count{font-size:12px;opacity:1;color:var(--muted)}
.ws .ws-skill-navigation button[aria-pressed=true]>.ws-skill-count{color:var(--text)}
/* Menus opened from the sidebar, chat rows and project cards (reka-ui Dropdown Menu). */
.ws-menu{z-index:80;min-width:200px;max-width:min(280px,calc(100vw - 24px));padding:5px;border:1px solid var(--line);border-radius:12px;background:var(--panel);color:var(--text);box-shadow:0 14px 40px rgb(30 30 50 / 16%);font-size:13px}
.ws-menu .ws-menu-item{display:flex;align-items:center;gap:9px;min-height:36px;padding:8px 10px;border-radius:8px;color:inherit;cursor:pointer;outline:none;user-select:none}
.ws-menu .ws-menu-item>svg{flex-shrink:0;color:var(--muted)}
.ws-menu .ws-menu-item[data-highlighted]{background:var(--panel-2)}
.ws-menu .ws-menu-item:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
.ws-menu .ws-menu-danger,.ws-menu .ws-menu-danger>svg{color:var(--no)}
.ws-menu .ws-menu-separator{height:1px;margin:4px 2px;background:var(--line)}
.ws-menu .ws-menu-note{max-width:250px;padding:6px 10px 4px;color:var(--muted);font-size:12px;line-height:18px}
@media (pointer:coarse){.ws-menu .ws-menu-item{min-height:44px}.ws .ws-side .ws-section-heading>.ws-section-toggle,.ws .ws-history .ws-show-all{min-height:40px}}
@media (prefers-reduced-motion:reduce){.ws .ws-section-heading .ws-section-toggle svg{transition:none}}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
}
</style>

<style scoped>.ws-inline-title{min-width:0;max-width:100%;position:relative}.ws-inline-title .ws-chat-title-input{width:clamp(120px,28vw,420px);max-width:100%;height:34px;border:1px solid transparent;border-radius:8px;padding:6px 9px;margin-left:-9px;background:transparent;color:var(--text);font:inherit;font-size:13px;font-weight:550;text-overflow:ellipsis}.ws-inline-title .ws-chat-title-input:hover{background:var(--panel);border-color:var(--line)}.ws-inline-title .ws-chat-title-input:focus{background:var(--panel);border-color:var(--accent);outline:2px solid color-mix(in srgb,var(--accent) 18%,transparent);text-overflow:clip}.ws-inline-title>span{position:absolute;top:100%;left:0;font-size:12px;color:var(--no);background:var(--panel);padding:8px;z-index:10}@media(max-width:500px){.ws-inline-title .ws-chat-title-input{width:150px}}</style>

<style scoped>.ws-chat-inline-form{flex:1;min-width:0;position:relative}.ws .ws-chat-inline-form input{width:100%;min-width:0;height:34px;border:1px solid var(--accent);border-radius:8px;background:var(--panel);padding:6px 9px;font-size:13px;outline:2px solid color-mix(in srgb,var(--accent) 15%,transparent)}.ws-chat-inline-form>span{font-size:11px;color:var(--no)}</style>
