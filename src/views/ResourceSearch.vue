<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue';
import {
  SearchIcon,
  SlidersHorizontalIcon,
  RefreshCwIcon,
  DownloadIcon,
  InfoIcon,
  SettingsIcon,
  XIcon,
  RotateCcwIcon,
  AlertTriangleIcon,
  ExternalLinkIcon,
  CheckCircleIcon,
  ChevronDownIcon,
  ChevronUpIcon,
} from 'lucide-vue-next';
import { usePtSearchStore } from '@/stores/ptSearch';
import { useAppStore } from '@/stores/app';
import { useAuthStore } from '@/stores/auth';
import { useTorrentStore } from '@/stores/torrent';
import { useI18n } from '@/i18n/useI18n';
import { appApiPath, resolveBaseUrl, usesDockerLogin } from '@/services/api';
import { pt, type Row, type Site, type SyncResult } from '@/services/ptApi';
import { groupRows, promotion, sizeLabel } from '@/utils/ptResults';
import DownloadConfirm from '@/components/pt/DownloadConfirm.vue';
import MediaHeader from '@/components/pt/MediaHeader.vue';
import CustomSelect from '@/components/CustomSelect.vue';

const {t,locale} = useI18n();
const store = usePtSearchStore();
const torrent = useTorrentStore();
const app = useAppStore();
const auth = useAuthStore();
const sites = ref<Site[]>([]);
const canMedia = ref(false);
const ready = ref(false);
const error = ref('');
const now = ref(Date.now()/1000);
const timer = setInterval(()=>now.value=Date.now()/1000,30000);
const marked = reactive(new Set<string>());
const confirming = ref<Row[]>([]);
const detail = ref<Row>();
const toastMessage = ref('');
let toastTimer: ReturnType<typeof setTimeout> | undefined;
function showToast(msg: string) {
  toastMessage.value = msg;
  if (toastTimer !== undefined) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastMessage.value = '';
    toastTimer = undefined;
  }, 3500);
}
function onDownloadDone(summary: { added: number; duplicate: number }) {
  if (summary.added > 0 && summary.duplicate > 0) {
    showToast(t('pt.downloadSuccessWithDup', { added: summary.added, duplicate: summary.duplicate }));
  } else if (summary.added > 0) {
    showToast(t('pt.downloadSuccess', { count: summary.added }));
  } else if (summary.duplicate > 0) {
    showToast(t('pt.downloadDuplicateOnly', { count: summary.duplicate }));
  }
}
const categories = ['movie','tv','anime','documentary','music','game','book','software','other'];
const technical = ['resolution','videoCodec','source'] as const;
const promoValues = ['normal','Free','2×Free','50%','30%','2×↑','2×50%','otherPromo','public','unknown','expired'];
const statusValues = ['added','fresh','pending'];
const syncing = ref(false);
const sitesExpanded = ref(false);
const siteQuery = ref('');
const summaryExpanded = ref(false);
const f = store.filters;
const ownerKey = computed(()=>`${app.url}|${app.simulationMode}|${auth.isLocked}|${app.username}`);
const canAdd = computed(()=>torrent.isConnected && !app.simulationMode && app.driverType==='qbittorrent'
  && (usesDockerLogin() || resolveBaseUrl(app.url) === appApiPath('v2')));
const hashes = computed(()=>new Set(torrent.torrents.map(r=>r.id.toLowerCase())));
function state(row:Row) {
  if (!canAdd.value || !row.infoHash) return 'pending';
  return hashes.value.has(row.infoHash) || store.addedHashes.has(row.infoHash) ? 'added' : 'fresh';
}
function onAdded(row:Row,hash:string) {
  row.infoHash = hash;
  store.addedHashes.add(hash);
  marked.delete(row.id);
  store.touch();
}
function label(key:string) {
  if (!/^[A-Za-z]+$/.test(key) || key==='Free') return key;
  const value=t('pt.'+key);
  return value==='pt.'+key ? t('pt.failed') : value;
}
function choices(key:typeof technical[number]) {
  return [...new Set(store.rows.map(r=>r[key]).filter((x):x is string=>!!x))];
}
function matchesFilters(r:Row, ignoreCategory=false) {
  const date = (r.publishTime || 0)*1000;
  return (ignoreCategory || !f.category || r.category===f.category)
    && (!f.site || r.siteId===f.site)
    && (!f.promo || promotion(r,now.value)===f.promo)
    && technical.every(k=>!f[k] || r[k]===f[k])
    && (!f.status || state(r)===f.status)
    && (!f.min || (r.size!=null && r.size>=Number(f.min)*2**30))
    && (!f.max || (r.size!=null && r.size<=Number(f.max)*2**30))
    && (!f.minimum || (r.seeders!=null && r.seeders>=Number(f.minimum)))
    && (!f.since || date>=new Date(f.since+'T00:00').getTime())
    && (!f.until || (!!date && date<=new Date(f.until+'T23:59:59').getTime()))
    && r.title.toLowerCase().includes(f.include.trim().toLowerCase())
    && (!f.exclude.trim() || !r.title.toLowerCase().includes(f.exclude.trim().toLowerCase()));
}
const visible = computed(()=>store.rows.filter(r=>matchesFilters(r,false)));
const categoryCounts = computed(()=>{
  const counts: Record<string, number> = { '': 0 };
  for (const c of categories) counts[c] = 0;
  for (const r of store.rows) {
    if (!matchesFilters(r, true)) continue;
    counts[''] = (counts[''] || 0) + 1;
    counts[r.category] = (counts[r.category] || 0) + 1;
  }
  return counts;
});
const activeFilterCount = computed(()=>
  Object.entries(f).filter(([k,v])=>k!=='category' && String(v).trim()!=='').length
);
const allSitesSelected = computed(()=>sites.value.length>0 && store.selectedSiteIds.length===sites.value.length);
const isCompactSites = computed(()=>sites.value.length > 6);
const hasMixedSiteTypes = computed(()=>new Set(sites.value.map(s=>s.type || 'private')).size > 1);
const filteredSites = computed(()=>{
  const q = siteQuery.value.trim().toLowerCase();
  if (!q) return sites.value;
  return sites.value.filter(s => s.name.toLowerCase().includes(q) || s.indexer.toLowerCase().includes(q));
});
const searchStats = computed(()=>{
  const entries = Object.entries(store.states);
  const total = entries.length;
  let done = 0;
  let success = 0;
  let empty = 0;
  const failedSites: Site[] = [];
  for (const [id, st] of entries) {
    if (['waiting', 'searching'].includes(st.state)) continue;
    done++;
    if (st.state === 'success') success++;
    else if (st.state === 'empty') empty++;
    else if (st.state !== 'cancelled') {
      const site = sites.value.find(s => s.id === id);
      if (site) failedSites.push(site);
    }
  }
  return { total, done, success, empty, failedCount: failedSites.length, failedSites };
});
function toggleAllSites() {
  store.selectedSiteIds = allSitesSelected.value ? [] : sites.value.map(s=>s.id);
  store.touch();
}
function selectSitesByType(type: 'private' | 'public') {
  store.selectedSiteIds = sites.value.filter(s => (s.type || 'private') === type).map(s => s.id);
  store.touch();
}
function retryFailed() {
  if (!searchStats.value.failedSites.length || store.running) return;
  void store.retrySites(searchStats.value.failedSites);
}
async function syncIndexers(isAuto = false) {
  if (syncing.value) return;
  syncing.value = true;
  error.value = '';
  try {
    const prevIds = new Set(sites.value.map(s => s.id));
    const res = await pt<SyncResult>('jackett/sync', {});
    sites.value = res.sites.filter(s => s.enabled);
    const validIds = new Set(sites.value.map(s => s.id));
    if (isAuto || !store.sitesInitialized || !store.selectedSiteIds.length) {
      store.selectedSiteIds = sites.value.map(s => s.id);
      store.sitesInitialized = true;
    } else {
      const kept = store.selectedSiteIds.filter(id => validIds.has(id));
      const added = sites.value.filter(s => !prevIds.has(s.id)).map(s => s.id);
      store.selectedSiteIds = [...new Set([...kept, ...added])];
    }
    if (isAuto) {
      if (res.created > 0 || sites.value.length > 0) {
        showToast(t('pt.autoSynced', { count: res.created || sites.value.length }));
      }
    } else if (res.created > 0 || res.updated > 0) {
      showToast(t('pt.syncSuccess', { total: res.total, created: res.created, updated: res.updated }));
    } else {
      showToast(t('pt.syncUpToDate', { total: res.total }));
    }
  } catch {
    if (!isAuto) showToast(t('pt.configuration'));
  } finally {
    syncing.value = false;
  }
}
function siteTypeBadge(type?: Site['type']) {
  if (type === 'public') return t('pt.public');
  if (type === 'semi-private') return t('pt.semiPrivate');
  return t('pt.private');
}
function selectCategory(c:string) {
  f.category = c;
  store.touch();
}
function resetAllFilters() {
  store.clearFilters();
  store.touch();
}
const sortOptions = computed(()=>(['seeders','size','publishTime'] as const).map(k=>({
  value: k,
  label: label(k) + ' ↓',
})));
const siteOptions = computed(()=>{
  const counts: Record<string, number> = {};
  for (const r of store.rows) counts[r.siteId] = (counts[r.siteId] || 0) + 1;
  return [
    { value: '', label: t('pt.all') },
    ...sites.value.map(s=>({
      value: s.id,
      label: store.rows.length ? `${s.name} (${counts[s.id] || 0})` : s.name,
    })),
  ];
});
const promoOptions = computed(()=>[
  { value: '', label: t('pt.all') },
  ...promoValues.map(p=>({ value: p, label: label(p) })),
]);
const statusOptions = computed(()=>[
  { value: '', label: t('pt.all') },
  ...statusValues.map(v=>({ value: v, label: label(v) })),
]);
function technicalOptions(k:typeof technical[number]) {
  return [{ value: '', label: t('pt.all') }, ...choices(k).map(v=>({ value: v, label: v }))];
}
const groups = computed(()=>groupRows(visible.value,store.media).map(g=>{
  g.rows.sort((a,b)=>(b[store.sort]??-1)-(a[store.sort]??-1));
  return g;
}));
const picked = computed(()=>visible.value.filter(r=>marked.has(r.id) && state(r)!=='added'));
const allVisibleSelected = computed(()=>{
  const selectable = visible.value.filter(r=>state(r)!=='added');
  return selectable.length>0 && selectable.every(r=>marked.has(r.id));
});
function toggle(rows:Row[]) {
  const selectable = rows.filter(r=>state(r)!=='added');
  const clear = selectable.every(r=>marked.has(r.id));
  for (const row of selectable) clear ? marked.delete(row.id) : marked.add(row.id);
  store.touch();
}
function submit(refresh=false) {
  const term = refresh ? store.lastQuery : store.query.trim();
  if (!term || !store.selectedSiteIds.length) return;
  store.query = term;
  marked.clear();
  void store.search(term,sites.value.filter(s=>store.selectedSiteIds.includes(s.id)),refresh);
}
function openConfirm(rows:Row[]) {
  store.touch();
  confirming.value = rows;
}
function openDetail(row:Row) {
  store.touch();
  detail.value = row;
}
watch(ownerKey, (val)=>{
  if (store.syncOwner(val)) {
    confirming.value=[];
    marked.clear();
    detail.value=undefined;
  }
});
watch(()=>store.sort, ()=>store.touch());
onBeforeUnmount(()=>{
  clearInterval(timer);
  if (toastTimer !== undefined) clearTimeout(toastTimer);
  store.touch();
});
onMounted(async()=>{
  store.syncOwner(ownerKey.value);
  store.touch();
  try {
    const caps = await pt<{media:boolean; configured?:boolean}>('capabilities');
    canMedia.value = caps.media;
    sites.value = (await pt<Site[]>('sites')).filter(s=>s.enabled);
    if (!sites.value.length && caps.configured) {
      await syncIndexers(true);
    }
    const validIds = new Set(sites.value.map(s=>s.id));
    if (!store.sitesInitialized) {
      store.selectedSiteIds = sites.value.map(s=>s.id);
      store.sitesInitialized = true;
    } else {
      store.selectedSiteIds = store.selectedSiteIds.filter(id=>validIds.has(id));
      if (!store.selectedSiteIds.length && sites.value.length && !store.lastQuery) {
        store.selectedSiteIds = sites.value.map(s=>s.id);
      }
    }
  } catch {error.value=t('pt.configuration')}
  finally { ready.value=true; }
});
</script>
<template>
  <div
    class="mx-auto px-2.5 sm:px-6 flex flex-col gap-3 sm:gap-5 text-base-content text-sm transition-all duration-300"
    :class="!store.lastQuery ? 'max-w-[1000px] pt-4 sm:pt-14 pb-6 sm:pb-8' : 'max-w-[1480px] py-3 sm:py-6'"
  >
    <!-- Floating Toast Notification -->
    <div
      v-if="toastMessage"
      role="status"
      class="toast toast-top toast-center z-[200] pointer-events-none transition-all duration-300"
    >
      <div class="alert shadow-2xl py-2 px-4 rounded-xl flex items-center gap-2 text-xs font-bold pointer-events-auto border bg-success text-success-content border-success/30">
        <CheckCircleIcon class="h-4 w-4 shrink-0" />
        <span>{{ toastMessage }}</span>
      </div>
    </div>

    <!-- Search Hero Card -->
    <section
      class="card glassmorphic shadow-xl rounded-2xl border border-base-content/10 flex flex-col gap-3 sm:gap-4 bg-gradient-to-br from-primary/[0.06] via-transparent to-secondary/[0.04] animate-fadeIn relative z-20"
      :class="!store.lastQuery ? 'p-3.5 sm:p-8' : 'p-3.5 sm:px-6 sm:py-5'"
    >
      <!-- Header -->
      <div class="flex items-center gap-2.5 sm:gap-3">
        <div
          class="rounded-xl bg-gradient-to-tr from-primary to-secondary text-primary-content shadow-lg shadow-primary/20 flex items-center justify-center shrink-0"
          :class="!store.lastQuery ? 'h-9 w-9 sm:h-11 sm:w-11' : 'h-8 w-8 sm:h-10 sm:w-10'"
        >
          <SearchIcon :class="!store.lastQuery ? 'w-4 h-4 sm:w-6 sm:h-6' : 'w-4 h-4 sm:w-5 sm:h-5'"/>
        </div>
        <div class="min-w-0">
          <h1
            class="font-black tracking-tight"
            :class="!store.lastQuery ? 'text-base sm:text-2xl' : 'text-base sm:text-xl'"
          >
            {{ t('pt.search') }}
          </h1>
          <p v-if="!store.lastQuery" class="text-[11px] sm:text-xs opacity-60 mt-0.5 truncate">{{ t('pt.hint') }}</p>
        </div>
        <div class="flex items-center gap-1.5 ml-auto shrink-0">
          <button
            type="button"
            class="btn btn-neutral btn-sm rounded-xl gap-1.5 font-bold text-xs border border-base-content/10 shrink-0"
            :disabled="syncing"
            :title="t('pt.sync')"
            @click="syncIndexers(false)"
          >
            <RefreshCwIcon class="w-4 h-4" :class="syncing ? 'animate-spin' : ''"/>
            <span class="hidden md:inline">{{ syncing ? t('pt.syncing') : t('pt.sync') }}</span>
          </button>
          <a
            href="#/settings?tab=pt"
            class="btn btn-neutral btn-sm rounded-xl gap-1.5 font-bold text-xs border border-base-content/10 shrink-0"
            :title="t('pt.sites')"
          >
            <SettingsIcon class="w-4 h-4"/>
            <span class="hidden sm:inline">{{ t('pt.sites') }}</span>
          </a>
        </div>
      </div>

      <!-- Query Bar -->
      <form
        @submit.prevent="submit()"
        class="flex items-center gap-1.5 sm:gap-2 p-1 sm:p-1.5 bg-base-200/90 rounded-2xl border border-base-content/15 shadow-inner focus-within:border-primary/60 focus-within:ring-2 focus-within:ring-primary/15 transition-all"
      >
        <SearchIcon class="w-5 h-5 shrink-0 opacity-45 ml-2.5 hidden sm:block"/>
        <input
          class="flex-1 min-w-0 px-2.5 sm:px-2 bg-transparent outline-none text-sm sm:text-base font-medium placeholder:text-base-content/45"
          v-model="store.query"
          maxlength="200"
          :placeholder="t('pt.query')"
          :aria-label="t('pt.query')"
        />
        <button
          v-if="store.query"
          type="button"
          class="btn btn-ghost btn-xs btn-circle text-base-content/60 hover:bg-base-content/10 shrink-0"
          :aria-label="t('pt.clear')"
          @click="store.query=''"
        >
          <XIcon class="w-3.5 h-3.5"/>
        </button>
        <button
          type="submit"
          class="btn btn-primary rounded-xl h-9 sm:h-11 min-h-0 px-3.5 sm:px-7 font-bold shrink-0 text-xs sm:text-sm disabled:shadow-none"
          :class="(!store.query.trim() || !store.selectedSiteIds.length) ? 'shadow-none' : 'shadow-lg shadow-primary/20'"
          :disabled="!store.query.trim() || !store.selectedSiteIds.length"
        >
          {{ t('pt.submit') }}
        </button>
      </form>

      <!-- Site Selector & Actions Row -->
      <div class="flex flex-col sm:flex-row sm:flex-wrap sm:items-center justify-between gap-2 sm:gap-2.5">
        <!-- Mobile top strip: label/count left, actions right -->
        <div class="flex items-center justify-between gap-2 sm:hidden">
          <div class="inline-flex items-center gap-1.5 shrink-0">
            <span class="text-xs font-bold opacity-65">{{ t('pt.selectedSites') }}</span>
            <span class="badge badge-sm bg-base-300 border-none font-bold tabular-nums">{{ store.selectedSiteIds.length }}/{{ sites.length }}</span>
            <button
              v-if="sites.length > 1"
              type="button"
              class="btn btn-ghost btn-xs rounded-lg font-semibold text-[11px] opacity-70 hover:opacity-100 px-1.5 h-6 min-h-0"
              @click="toggleAllSites"
            >
              {{ t(allSitesSelected ? 'pt.deselectAllSites' : 'pt.selectAllSites') }}
            </button>
          </div>
          <div class="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              class="btn btn-sm rounded-xl font-bold gap-1 border h-8 min-h-0 px-2.5 text-xs"
              :class="store.advanced || activeFilterCount ? 'bg-primary/15 text-primary border-primary/30 hover:bg-primary/20' : 'btn-neutral border-base-content/10'"
              @click="store.advanced=!store.advanced; store.touch()"
            >
              <SlidersHorizontalIcon class="w-3.5 h-3.5"/>
              <span>{{ t('pt.advanced') }}</span>
              <span v-if="activeFilterCount" class="badge badge-primary badge-xs font-bold">{{ activeFilterCount }}</span>
            </button>
            <button
              v-if="store.running"
              type="button"
              class="btn btn-sm btn-error btn-outline rounded-xl font-bold h-8 min-h-0 px-2.5 text-xs"
              @click="store.cancel"
            >
              {{ t('common.cancel') }}
            </button>
            <button
              v-else-if="store.lastQuery"
              type="button"
              class="btn btn-neutral btn-sm btn-square rounded-xl border border-base-content/10 h-8 w-8 min-h-0"
              :disabled="!store.selectedSiteIds.length"
              @click="submit(true)"
              :title="t('pt.refresh')"
            >
              <RefreshCwIcon class="w-3.5 h-3.5"/>
            </button>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-1.5 sm:gap-2 flex-1 min-w-0" aria-live="polite">
          <div class="hidden sm:inline-flex items-center gap-1.5 mr-1 shrink-0">
            <span class="text-xs font-bold opacity-65">{{ t('pt.selectedSites') }}</span>
            <span class="badge badge-sm bg-base-300 border-none font-bold tabular-nums">{{ store.selectedSiteIds.length }}/{{ sites.length }}</span>
            <button
              v-if="sites.length > 1"
              type="button"
              class="btn btn-ghost btn-xs rounded-lg font-semibold text-[11px] opacity-70 hover:opacity-100 px-1.5 h-6 min-h-0"
              @click="toggleAllSites"
            >
              {{ t(allSitesSelected ? 'pt.deselectAllSites' : 'pt.selectAllSites') }}
            </button>
            <template v-if="isCompactSites && hasMixedSiteTypes">
              <button type="button" class="btn btn-ghost btn-xs rounded-lg font-semibold text-[11px] opacity-70 hover:opacity-100 px-1.5 h-6 min-h-0" @click="selectSitesByType('private')">{{ t('pt.selectPrivate') }}</button>
              <button type="button" class="btn btn-ghost btn-xs rounded-lg font-semibold text-[11px] opacity-70 hover:opacity-100 px-1.5 h-6 min-h-0" @click="selectSitesByType('public')">{{ t('pt.selectPublic') }}</button>
            </template>
          </div>
          <template v-if="!isCompactSites">
            <label
              v-for="s in sites"
              :key="s.id"
              class="inline-flex items-center gap-1.5 sm:gap-2 rounded-xl px-2.5 sm:px-3 py-1.5 min-h-[34px] border text-xs font-bold cursor-pointer select-none transition-all"
              :class="store.selectedSiteIds.includes(s.id)
                ? 'bg-primary/10 border-primary/35 text-base-content shadow-sm'
                : 'bg-base-200/60 border-base-content/10 text-base-content/65 hover:bg-base-200 hover:border-base-content/20'"
            >
              <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded shrink-0" v-model="store.selectedSiteIds" :value="s.id" @change="store.touch()"/>
              <span class="whitespace-nowrap">{{ s.name }}</span>
              <template v-for="st in [store.states[s.id]]" :key="s.id">
                <template v-if="st">
                  <span v-if="st.state==='searching'" class="loading loading-spinner loading-xs text-primary"></span>
                  <span
                    v-else
                    class="text-[11px] font-semibold tabular-nums whitespace-nowrap"
                    :class="st.state==='success'?'text-success':st.state==='empty'?'opacity-60':'text-error'"
                    :title="st.elapsed+' ms'"
                  >
                    {{ st.state==='success'?st.count:label(st.state) }}<span class="hidden sm:inline opacity-70"> · {{ (st.elapsed/1000).toFixed(1) }}s</span>
                  </span>
                  <span v-if="st.cached" class="badge badge-xs bg-info/15 text-info border-none font-bold">{{ t('pt.cached') }}</span>
                  <span v-if="st.partial" class="badge badge-xs bg-warning/15 text-warning border-none font-bold">{{ t('pt.partial') }}</span>
                </template>
              </template>
            </label>
          </template>
          <template v-else>
            <div v-if="hasMixedSiteTypes" class="inline-flex sm:hidden items-center gap-1">
              <button type="button" class="btn btn-ghost btn-xs rounded-lg font-semibold text-[11px] opacity-75 px-1.5 h-6 min-h-0" @click="selectSitesByType('private')">{{ t('pt.selectPrivate') }}</button>
              <button type="button" class="btn btn-ghost btn-xs rounded-lg font-semibold text-[11px] opacity-75 px-1.5 h-6 min-h-0" @click="selectSitesByType('public')">{{ t('pt.selectPublic') }}</button>
            </div>
            <button
              type="button"
              class="btn btn-xs rounded-xl font-bold gap-1 h-7 min-h-0 px-2.5"
              :class="sitesExpanded ? 'btn-primary' : 'btn-neutral border border-base-content/10'"
              @click="sitesExpanded = !sitesExpanded"
            >
              <span>{{ t(sitesExpanded ? 'pt.collapseSites' : 'pt.expandSites') }}</span>
              <ChevronUpIcon v-if="sitesExpanded" class="w-3.5 h-3.5"/>
              <ChevronDownIcon v-else class="w-3.5 h-3.5"/>
            </button>
          </template>
        </div>

        <div class="hidden sm:flex items-center gap-2 shrink-0">
          <button
            type="button"
            class="btn btn-sm rounded-xl font-bold gap-1.5 border"
            :class="store.advanced || activeFilterCount ? 'bg-primary/15 text-primary border-primary/30 hover:bg-primary/20' : 'btn-neutral border-base-content/10'"
            @click="store.advanced=!store.advanced; store.touch()"
          >
            <SlidersHorizontalIcon class="w-4 h-4"/>
            <span>{{ t('pt.advanced') }}</span>
            <span v-if="activeFilterCount" class="badge badge-primary badge-xs font-bold">{{ activeFilterCount }}</span>
          </button>
          <button
            v-if="store.running"
            type="button"
            class="btn btn-sm btn-error btn-outline rounded-xl font-bold"
            @click="store.cancel"
          >
            {{ t('common.cancel') }}
          </button>
          <button
            v-else-if="store.lastQuery"
            type="button"
            class="btn btn-neutral btn-sm btn-square rounded-xl border border-base-content/10"
            :disabled="!store.selectedSiteIds.length"
            @click="submit(true)"
            :title="t('pt.refresh')"
          >
            <RefreshCwIcon class="w-4 h-4"/>
          </button>
        </div>
      </div>

      <!-- Expanded Compact Site Picker -->
      <div v-if="isCompactSites && sitesExpanded" class="rounded-xl bg-base-200/50 border border-base-content/10 p-3 flex flex-col gap-2.5 animate-fadeIn">
        <label class="flex items-center gap-1.5 bg-base-100 border border-base-content/10 rounded-xl px-2.5 h-8 max-w-sm">
          <SearchIcon class="w-3.5 h-3.5 opacity-50 shrink-0"/>
          <input v-model="siteQuery" class="bg-transparent outline-none text-xs w-full" :placeholder="t('pt.filterSites')"/>
        </label>
        <div class="flex flex-wrap gap-1.5 max-h-56 overflow-y-auto pr-1">
          <label
            v-for="s in filteredSites"
            :key="s.id"
            class="inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 min-h-[32px] border text-xs font-bold cursor-pointer select-none transition-all"
            :class="store.selectedSiteIds.includes(s.id)
              ? 'bg-primary/10 border-primary/35 text-base-content shadow-sm'
              : 'bg-base-100/70 border-base-content/10 text-base-content/65 hover:bg-base-100 hover:border-base-content/20'"
          >
            <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded shrink-0" v-model="store.selectedSiteIds" :value="s.id" @change="store.touch()"/>
            <span class="whitespace-nowrap">{{ s.name }}</span>
            <span v-if="s.type === 'public'" class="badge badge-xs bg-info/15 text-info border-none font-semibold">{{ siteTypeBadge(s.type) }}</span>
            <template v-for="st in [store.states[s.id]]" :key="s.id">
              <template v-if="st">
                <span v-if="st.state==='searching'" class="loading loading-spinner loading-xs text-primary"></span>
                <span
                  v-else
                  class="text-[11px] font-semibold tabular-nums whitespace-nowrap"
                  :class="st.state==='success'?'text-success':st.state==='empty'?'opacity-60':'text-error'"
                >{{ st.state==='success'?st.count:label(st.state) }}</span>
              </template>
            </template>
          </label>
        </div>
      </div>

      <!-- Category Tabs Row -->
      <div class="flex items-center gap-1.5 overflow-x-auto -mx-1 px-1 pt-2.5 sm:pt-3 border-t border-base-content/10 pb-0.5 scrollbar-none">
        <button
          v-for="c in ['',...categories]"
          :key="c"
          type="button"
          class="inline-flex items-center gap-1.5 whitespace-nowrap py-1.5 px-2.5 sm:px-3.5 rounded-xl text-xs transition-all shrink-0"
          :class="f.category===c
            ? 'bg-primary text-primary-content shadow-md shadow-primary/20 font-bold'
            : 'bg-base-200/60 text-base-content/70 hover:bg-base-200 hover:text-base-content font-semibold'"
          @click="selectCategory(c)"
        >
          <span>{{ label(c||'all') }}</span>
          <span
            v-if="store.rows.length"
            class="badge badge-xs border-none font-bold tabular-nums"
            :class="f.category===c ? 'bg-primary-content/20 text-primary-content' : 'bg-base-300 text-base-content/65'"
          >
            {{ categoryCounts[c] ?? 0 }}
          </span>
        </button>
      </div>

      <!-- Warning Banner -->
      <div
        v-if="error || (ready && !sites.length)"
        class="bg-warning/10 border border-warning/30 rounded-2xl p-3 sm:p-3.5 flex items-center justify-between gap-3 text-xs font-semibold"
      >
        <div class="flex items-center gap-2 min-w-0">
          <AlertTriangleIcon class="w-4 h-4 text-warning shrink-0"/>
          <span class="truncate">{{ error || t('pt.noSites') }}</span>
        </div>
        <a href="#/settings?tab=pt" class="btn btn-warning btn-sm rounded-xl font-bold shrink-0">
          {{ t('pt.sites') }}
        </a>
      </div>

      <!-- Advanced Filters Panel -->
      <div v-if="store.advanced" class="rounded-xl bg-base-200/50 border border-base-content/10 p-3 sm:p-4 flex flex-col gap-3 animate-fadeIn">
        <div class="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 sm:gap-2.5">
          <div class="flex flex-col gap-1 min-w-0">
            <span class="text-[11px] font-bold uppercase tracking-wide opacity-70 truncate">{{ t('pt.sites') }}</span>
            <CustomSelect size="sm" v-model="f.site" :options="siteOptions" @change="store.touch()" />
          </div>
          <div class="flex flex-col gap-1 min-w-0">
            <span class="text-[11px] font-bold uppercase tracking-wide opacity-70 truncate">{{ t('pt.promo') }}</span>
            <CustomSelect size="sm" v-model="f.promo" :options="promoOptions" @change="store.touch()" />
          </div>
          <div v-for="k in technical" :key="k" class="flex flex-col gap-1 min-w-0">
            <span class="text-[11px] font-bold uppercase tracking-wide opacity-70 truncate">{{ label(k) }}</span>
            <CustomSelect size="sm" v-model="f[k]" :options="technicalOptions(k)" @change="store.touch()" />
          </div>
          <div class="flex flex-col gap-1 min-w-0">
            <span class="text-[11px] font-bold uppercase tracking-wide opacity-70 truncate">{{ t('pt.status') }}</span>
            <CustomSelect size="sm" v-model="f.status" :options="statusOptions" @change="store.touch()" />
          </div>
        </div>
        <div class="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2 sm:gap-2.5 items-end">
          <label v-for="k in (['min','max','minimum','since','until','include','exclude'] as const)" :key="k" class="flex flex-col gap-1 min-w-0">
            <span class="text-[11px] font-bold uppercase tracking-wide opacity-70 truncate">{{ label(k) }}</span>
            <input
              :type="['since','until'].includes(k)?'date':['include','exclude'].includes(k)?'text':'number'"
              min="0"
              v-model="f[k]"
              @change="store.touch()"
              class="input input-bordered input-sm w-full min-w-0 rounded-xl bg-base-100 border-base-content/15 focus:outline-none focus:border-primary text-xs h-9 px-2.5"
            />
          </label>
          <button
            type="button"
            class="btn btn-neutral btn-sm rounded-xl h-9 w-full font-bold gap-1 col-span-2 sm:col-span-1"
            @click="resetAllFilters"
          >
            <RotateCcwIcon class="w-3.5 h-3.5"/>
            <span>{{ t('pt.resetFilters') }}</span>
          </button>
        </div>
      </div>
    </section>

    <!-- Search Progress & Retry Summary Bar -->
    <div
      v-if="store.lastQuery && searchStats.total > 0 && (isCompactSites || searchStats.failedCount > 0)"
      class="rounded-2xl bg-base-100 border border-base-content/10 shadow-sm px-3.5 py-2.5 flex flex-col gap-2 animate-fadeIn"
    >
      <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
        <div class="flex flex-wrap items-center gap-2 font-semibold">
          <span v-if="store.running" class="loading loading-spinner loading-xs text-primary"></span>
          <span class="tabular-nums">{{ t('pt.doneCount', { done: searchStats.done, total: searchStats.total }) }}</span>
          <span v-if="searchStats.success" class="badge badge-sm bg-success/15 text-success border-none font-bold tabular-nums">{{ searchStats.success }} {{ t('pt.success') }}</span>
          <span v-if="searchStats.empty" class="badge badge-sm bg-base-200 text-base-content/70 border-none font-bold tabular-nums">{{ searchStats.empty }} {{ t('pt.empty') }}</span>
          <span v-if="searchStats.failedCount" class="badge badge-sm bg-error/15 text-error border-none font-bold tabular-nums">{{ t('pt.failedCount', { count: searchStats.failedCount }) }}</span>
        </div>
        <div class="flex items-center gap-1.5">
          <button
            v-if="searchStats.failedCount && !store.running"
            type="button"
            class="btn btn-xs btn-error btn-outline rounded-lg font-bold gap-1"
            @click="retryFailed"
          >
            <RefreshCwIcon class="w-3 h-3"/>
            {{ t('pt.retryFailed', { count: searchStats.failedCount }) }}
          </button>
          <button
            type="button"
            class="btn btn-xs btn-ghost rounded-lg font-semibold gap-1"
            @click="summaryExpanded = !summaryExpanded"
          >
            <span>{{ t(summaryExpanded ? 'pt.hide' : 'pt.details') }}</span>
            <ChevronUpIcon v-if="summaryExpanded" class="w-3 h-3"/>
            <ChevronDownIcon v-else class="w-3 h-3"/>
          </button>
        </div>
      </div>
      <div v-if="summaryExpanded" class="flex flex-wrap gap-1.5 pt-1.5 border-t border-base-content/10">
        <button
          v-for="s in sites.filter(site => store.states[site.id])"
          :key="s.id"
          type="button"
          class="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[11px] font-semibold border transition-colors"
          :class="store.states[s.id]?.state==='success'
            ? (f.site === s.id ? 'bg-primary text-primary-content border-primary' : 'bg-success/10 border-success/25 text-success hover:bg-success/20')
            : store.states[s.id]?.state==='empty'
              ? 'bg-base-200/70 border-base-content/10 opacity-70'
              : 'bg-error/10 border-error/25 text-error'"
          @click="store.states[s.id]?.state==='success' && (f.site = f.site === s.id ? '' : s.id, store.touch())"
        >
          <span>{{ s.name }}</span>
          <span class="tabular-nums">{{ store.states[s.id]?.state==='success' ? store.states[s.id]?.count : label(store.states[s.id]?.state || '') }}</span>
        </button>
      </div>
    </div>

    <!-- Results Toolbar -->
    <div
      v-if="store.lastQuery"
      class="flex flex-col sm:flex-row sm:flex-wrap sm:items-center justify-between gap-2.5 p-3 sm:px-4 rounded-2xl bg-base-100 border border-base-content/10 shadow-sm relative z-10 animate-fadeIn"
    >
      <div class="flex flex-wrap items-center gap-2.5 sm:gap-3 min-w-0">
        <label class="inline-flex items-center gap-2 cursor-pointer select-none shrink-0">
          <input
            type="checkbox"
            class="checkbox checkbox-primary checkbox-sm rounded-lg"
            :checked="allVisibleSelected"
            @change="toggle(visible)"
          />
          <span class="text-xs font-extrabold opacity-80">{{ t('common.selectAll') }}</span>
        </label>
        <div class="h-4 w-px bg-base-content/15 hidden sm:block"></div>
        <b class="text-xs sm:text-sm font-black tabular-nums">
          {{ groups.filter(g=>g.key!=='flat').length }} {{ t('pt.works') }} · {{ visible.length }} {{ t('pt.count') }}
        </b>
        <span v-if="!canAdd" class="badge badge-warning badge-sm h-auto py-0.5 bg-warning/15 text-warning border border-warning/30 font-semibold whitespace-normal text-left">
          {{ t('pt.disconnect') }}
        </span>
      </div>

      <div class="flex flex-wrap items-center gap-2 w-full sm:w-auto">
        <CustomSelect
          size="sm"
          v-model="store.sort"
          :options="sortOptions"
          :label-prefix="t('pt.sort') + ': '"
          class="flex-1 sm:flex-none sm:w-44 min-w-[140px]"
        />
        <span v-if="marked.size>picked.length" class="text-xs opacity-70 font-semibold">
          {{ marked.size-picked.length }} {{ t('pt.hidden') }}
        </span>
        <button
          v-if="picked.length"
          type="button"
          class="btn btn-sm btn-primary rounded-xl font-bold gap-1.5 shrink-0 disabled:shadow-none"
          :class="!canAdd ? 'shadow-none' : 'shadow-lg shadow-primary/20'"
          :disabled="!canAdd"
          @click="openConfirm(picked)"
        >
          <DownloadIcon class="w-3.5 h-3.5"/>
          <span>{{ t('pt.batch') }} ({{ picked.length }})</span>
        </button>
      </div>
    </div>

    <!-- Empty / Loading State -->
    <div
      v-if="store.lastQuery && !visible.length"
      class="card bg-base-100 border border-base-content/10 shadow-md rounded-2xl p-10 sm:p-12 text-center flex flex-col items-center justify-center gap-3 animate-fadeIn"
    >
      <span v-if="store.running" class="loading loading-spinner loading-lg text-primary"></span>
      <template v-else>
        <SearchIcon class="w-10 h-10 opacity-30"/>
        <p class="font-bold text-base opacity-70">{{ t('pt.noMatch') }}</p>
        <button
          v-if="activeFilterCount || f.category"
          type="button"
          class="btn btn-neutral btn-sm rounded-xl font-bold gap-1.5 mt-1"
          @click="resetAllFilters"
        >
          <RotateCcwIcon class="w-3.5 h-3.5"/>
          {{ t('pt.resetFilters') }}
        </button>
      </template>
    </div>

    <!-- Result Groups -->
    <article
      v-for="g in groups"
      :key="g.key"
      class="rounded-2xl bg-base-100 border border-base-content/10 shadow-md overflow-hidden animate-fadeIn"
    >
      <MediaHeader v-if="g.key!=='flat'" :group="g" @visible="canMedia && store.enrich(g.rows[0]!,locale)"/>
      <h2 v-else-if="groups.length>1" class="px-4 sm:px-5 py-3 sm:py-3.5 font-black text-sm sm:text-base border-b border-base-content/10 bg-base-200/40">{{ t('pt.flat') }}</h2>
      <div class="overflow-x-auto">
        <table class="table table-xs w-full">
          <thead class="bg-base-200/70 border-b border-base-content/10">
            <tr>
              <th class="w-10">
                <input
                  class="checkbox checkbox-primary checkbox-xs rounded"
                  type="checkbox"
                  :aria-label="t('common.selectAll')"
                  :checked="g.rows.length>0 && g.rows.every(r=>marked.has(r.id)||state(r)==='added')"
                  @change="toggle(g.rows)"
                />
              </th>
              <th v-for="k in ['sites','title','promo','size','peers','publishTime','actions']" :key="k">{{ label(k) }}</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="r in g.rows"
              :key="r.id"
              class="hover border-b border-base-content/5 last:border-b-0 transition-colors"
              :class="marked.has(r.id) ? 'bg-primary/5' : ''"
            >
              <td>
                <input
                  type="checkbox"
                  class="checkbox checkbox-primary checkbox-xs rounded"
                  :aria-label="r.title"
                  :disabled="state(r)==='added'"
                  :checked="marked.has(r.id)"
                  @change="toggle([r])"
                />
              </td>
              <td class="site-cell">
                <b class="text-secondary font-bold">{{ r.siteName }}</b>
                <small class="site-cat block max-w-32 truncate opacity-60 mt-0.5" :title="r.originalCategory || r.indexerCategory || ''">{{ r.originalCategory || r.indexerCategory || '—' }}</small>
              </td>
              <td class="title">
                <a v-if="r.detailUrl" class="font-bold hover:text-primary transition-colors inline-flex items-baseline gap-1" :href="r.detailUrl" target="_blank" rel="noreferrer">
                  <span>{{ r.title }}</span>
                  <ExternalLinkIcon class="w-3 h-3 opacity-40 shrink-0 self-center"/>
                </a>
                <strong v-else class="font-bold">{{ r.title }}</strong>
                <div v-if="r.subtitle" class="opacity-65 line-clamp-1 text-xs mt-0.5">{{ r.subtitle }}</div>
                <div v-if="r.resolution || r.videoCodec || r.source || r.downloadType === 'magnet'" class="flex flex-wrap gap-1 mt-1.5">
                  <span v-if="r.downloadType === 'magnet'" class="rounded-md bg-accent/15 text-accent border border-accent/25 px-1.5 py-0.5 text-[10px] font-bold">{{ t('pt.magnet') }}</span>
                  <span
                    v-for="tag in [r.resolution,r.videoCodec,r.source].filter(Boolean)"
                    :key="String(tag)"
                    class="rounded-md bg-base-200 border border-base-content/10 px-1.5 py-0.5 text-[10px] font-bold opacity-85"
                  >{{ tag }}</span>
                </div>
              </td>
              <td class="promo-cell">
                <span
                  class="badge badge-sm font-bold border-none"
                  :class="promotion(r,now).includes('Free') ? 'bg-success/15 text-success' : (r.downloadFactor??1)<1 ? 'bg-info/15 text-info' : promotion(r,now)==='public' ? 'bg-base-200 text-base-content/75' : 'bg-base-200 text-base-content/70'"
                >
                  {{ label(promotion(r,now)) }}
                </span>
                <small class="promo-time block opacity-55 mt-0.5" :title="t('pt.updated')">{{ new Date(r.fetchedAt*1000).toLocaleTimeString() }}</small>
                <small v-if="r.promotionExpireTime && r.promotionExpireTime>now" class="promo-expire block text-warning font-semibold">{{ Math.ceil((r.promotionExpireTime-now)/60) }} min</small>
              </td>
              <td class="font-black tabular-nums">{{ sizeLabel(r.size) }}</td>
              <td class="space-x-2 tabular-nums">
                <b class="text-success">↑ {{ r.seeders ?? '—' }}</b>
                <span class="text-info font-semibold">↓ {{ r.leechers ?? '—' }}</span>
                <span class="opacity-55">✓ {{ r.completed ?? '—' }}</span>
              </td>
              <td class="opacity-65 tabular-nums">{{ r.publishTime?new Date(r.publishTime*1000).toLocaleDateString():'—' }}</td>
              <td class="actions-cell">
                <div class="flex items-center gap-1">
                  <button type="button" :title="t('pt.details')" class="btn btn-xs btn-ghost btn-square rounded-lg min-h-[32px] min-w-[32px]" @click="openDetail(r)">
                    <InfoIcon class="w-4 h-4"/>
                  </button>
                  <button
                    type="button"
                    class="btn btn-sm rounded-xl font-bold gap-1"
                    :class="state(r)==='added' ? 'btn-neutral opacity-65' : 'btn-primary btn-outline'"
                    :title="label(state(r))"
                    :disabled="!canAdd || state(r)==='added'"
                    @click="openConfirm([r])"
                  >
                    <DownloadIcon class="w-3.5 h-3.5"/>
                    <span>{{ label(state(r)==='added'?'added':'download') }}</span>
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </article>

    <DownloadConfirm v-if="confirming.length" :rows="confirming" @close="confirming=[]" @added="onAdded" @done="onDownloadDone"/>

    <!-- Detail Modal -->
    <dialog open v-if="detail" class="modal modal-open bg-black/60 backdrop-blur-sm z-50" @click.self="detail=undefined">
      <div class="modal-box w-[95vw] max-w-xl max-h-[85vh] overflow-y-auto bg-base-100 border border-base-content/10 rounded-2xl shadow-2xl p-4 sm:p-6 flex flex-col gap-3 break-words">
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0">
            <h3 class="font-black text-sm sm:text-base leading-snug">{{ detail.title }}</h3>
            <p v-if="detail.subtitle" class="text-xs opacity-70 mt-1">{{ detail.subtitle }}</p>
          </div>
          <button type="button" class="btn btn-ghost btn-xs btn-circle shrink-0" :aria-label="t('common.close')" @click="detail=undefined">
            <XIcon class="w-4 h-4"/>
          </button>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs bg-base-200/60 border border-base-content/10 rounded-xl p-3.5">
          <div>
            <span class="opacity-55 block">{{ t('pt.original') }}</span>
            <span class="font-bold">{{ detail.originalCategory || '—' }} #{{ detail.originalCategoryId || '—' }}</span>
          </div>
          <div>
            <span class="opacity-55 block">{{ t('pt.index') }}</span>
            <span class="font-bold">{{ detail.indexerCategory || '—' }}</span>
          </div>
          <div>
            <span class="opacity-55 block">{{ t('pt.promo') }}</span>
            <span class="font-bold">↓ {{ detail.downloadFactor ?? '?' }}× · ↑ {{ detail.uploadFactor ?? '?' }}×</span>
          </div>
          <div>
            <span class="opacity-55 block">{{ t('pt.updated') }}</span>
            <span class="font-bold">{{ new Date(detail.fetchedAt*1000).toLocaleString() }}</span>
          </div>
        </div>
        <p class="text-xs opacity-60">{{ t('pt.preview') }}</p>
        <div class="modal-action mt-1">
          <button type="button" class="btn btn-neutral btn-sm rounded-xl font-bold" @click="detail=undefined">{{ t('common.close') }}</button>
        </div>
      </div>
    </dialog>
  </div>
</template>
<style scoped>
table { font-variant-numeric: tabular-nums; }
td, th { @apply px-3 py-3 whitespace-nowrap; }
td { @apply text-xs; }
th { @apply text-base-content/60 font-bold uppercase tracking-wider text-[11px]; }
.title { @apply whitespace-normal break-words text-[13px] leading-5; width: 43%; min-width: 16rem; overflow-wrap: anywhere; }
td:first-child, th:first-child { @apply pl-5; }
td:last-child, th:last-child { @apply pr-5; }
.scrollbar-none { scrollbar-width: none; -ms-overflow-style: none; }
.scrollbar-none::-webkit-scrollbar { display: none; }
@media (max-width: 1100px) {
  table, tbody { display: block; }
  thead { display: none; }
  tr { @apply flex flex-wrap gap-x-2.5 gap-y-2 items-center p-3.5 border-t border-base-content/10; }
  td, td:first-child, td:last-child { @apply p-0; }
  td.site-cell { @apply flex items-center gap-1.5 min-w-0; order: 0; }
  td.site-cell .site-cat { @apply inline mt-0 max-w-28; }
  td.promo-cell { order: 0; margin-left: auto; @apply flex items-center gap-1.5; }
  td.promo-cell .promo-time { display: none; }
  td.promo-cell .promo-expire { @apply inline; }
  td.title { order: 1; width: 100%; min-width: 0; font-size: 13.5px; line-height: 1.4; }
  td:nth-child(n+5) { order: 2; }
  td.actions-cell { order: 2; margin-left: auto; }
  td.actions-cell button { min-height: 34px; }
}
</style>
