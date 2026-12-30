<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { PencilIcon, Trash2Icon, RadioTowerIcon, PlusIcon, SearchIcon } from 'lucide-vue-next';
import { useI18n } from '@/i18n/useI18n';
import { pt, type Site, type SiteType, type SyncResult } from '@/services/ptApi';
import { usePtSearchStore } from '@/stores/ptSearch';
const { t } = useI18n();
const ptSearch = usePtSearchStore();
const connection = reactive({ url:'', apiKey:'', tmdb:'', fixed:false, managed:false, proxy:false, hasKey:false, hasTmdb:false, clearapiKey:false, cleartmdb:false });
const savedUrl = ref('');
const sites = ref<Site[]>([]);
const found = ref<Pick<Site,'name'|'indexer'>[]>([]);
const draft = ref<Site>();
const mapping = ref('');
const busy = ref(false);
const error = ref('');
const message = ref('');
const siteFilter = ref('');
const typeFilter = ref<'' | SiteType | 'missing'>('');
const tests = reactive<Record<string,string>>({});
const suggestions = reactive<Record<string,string[]>>({});

function acceptLabels() {
  if (!draft.value || !confirm(t('pt.verify'))) return;
  const lines = mapping.value.split('\n').filter(Boolean);
  const known = new Set(lines.map(line=>line.split('=')[0]));
  const additions = (suggestions[draft.value.id] || []).filter(line=>!known.has(line.split('=')[0]));
  mapping.value = [...lines,...additions].join('\n');
}

const manualFound = computed(() =>
  found.value.filter(f => !sites.value.some(s => s.indexer.toLowerCase() === f.indexer.toLowerCase()))
);

const missingSites = computed(() => sites.value.filter(s => s.missingInJackett));
const showListToolbar = computed(() => sites.value.length > 5 || missingSites.value.length > 0);
const typeFilterOptions = computed<{ value: '' | SiteType | 'missing'; label: string }[]>(() => [
  { value: '', label: 'pt.all' },
  { value: 'private', label: 'pt.private' },
  { value: 'semi-private', label: 'pt.semiPrivate' },
  { value: 'public', label: 'pt.public' },
  ...(missingSites.value.length ? [{ value: 'missing' as const, label: 'pt.missingInJackett' }] : []),
]);
const filteredSites = computed(() => {
  const q = siteFilter.value.trim().toLowerCase();
  return sites.value.filter(s => {
    if (typeFilter.value === 'missing' && !s.missingInJackett) return false;
    if (typeFilter.value && typeFilter.value !== 'missing' && (s.type || 'private') !== typeFilter.value) return false;
    if (!q) return true;
    return s.name.toLowerCase().includes(q) || s.indexer.toLowerCase().includes(q);
  });
});

function typeLabel(type?: SiteType) {
  if (type === 'public') return t('pt.public');
  if (type === 'semi-private') return t('pt.semiPrivate');
  return t('pt.private');
}
function typeBadgeClass(type?: SiteType) {
  if (type === 'public') return 'bg-info/15 text-info';
  if (type === 'semi-private') return 'bg-secondary/15 text-secondary';
  return 'bg-primary/15 text-primary';
}

async function saveConnection() {
  const {url,apiKey,tmdb,clearapiKey,cleartmdb} = connection;
  const saved = await pt<{version:string}>('integrations',{url,apiKey,tmdb,clearapiKey,cleartmdb});
  const current = await pt<{version:string}>('integrations').catch(()=>null);
  if (!saved.version || current?.version !== saved.version) throw new Error('saveUnverified');
  Object.assign(connection,current,{apiKey:'',tmdb:'',clearapiKey:false,cleartmdb:false});
  savedUrl.value = connection.url;
  found.value = [];
  ptSearch.reset();
  message.value = t('pt.saveChecked');
}
async function load() {
  Object.assign(connection, await pt('integrations'), {apiKey:'', tmdb:'', clearapiKey:false, cleartmdb:false});
  savedUrl.value = connection.url;
  sites.value = await pt('sites');
}
async function run(fn:()=>Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  error.value = message.value = '';
  try { await fn(); }
  catch (e) { error.value = t('pt.' + (e instanceof Error && /^\w+$/.test(e.message) ? e.message : 'failed')); }
  finally { busy.value = false; }
}
function discover(testOnly:boolean) {
  void run(async()=>{
    found.value = [];
    if (connection.url !== savedUrl.value || connection.apiKey || connection.clearapiKey) {
      throw new Error('jackettUnsaved');
    }
    try {
      if (testOnly) {
        const count = (await pt<{count:number}>('jackett/test',{})).count;
        message.value = t('pt.jackettOk', {count});
        return;
      }
      const res = await pt<SyncResult>('jackett/sync',{});
      sites.value = res.sites;
      found.value = res.failed || [];
      if (res.created > 0 || res.updated > 0 || res.missing > 0) {
        ptSearch.reset();
      }
      if (res.failed?.length) {
        message.value = t('pt.syncPartial', {total: res.total, created: res.created, updated: res.updated, failed: res.failed.length});
      } else if (res.missing > 0) {
        message.value = t('pt.syncWithMissing', {total: res.total, created: res.created, updated: res.updated, missing: res.missing});
      } else if (res.created === 0 && res.updated === 0) {
        message.value = t('pt.syncUpToDate', {total: res.total});
      } else {
        message.value = t('pt.syncSuccess', {total: res.total, created: res.created, updated: res.updated});
      }
    } catch(e) {
      const code = e instanceof Error ? e.message : '';
      const http = /^jackettHttp(\d{3})$/.exec(code)?.[1];
      if (!http) throw e;
      const key = ['401','403','404'].includes(http) ? 'jackettHttp'+http :
        http.startsWith('3') ? 'jackettRedirect' : 'upstream';
      error.value = 'Jackett · HTTP '+http+' · '+t('pt.'+key);
    }
  });
}
onMounted(() => run(load));
function edit(site?: Site, indexer='', name='') {
  draft.value = site ? {...site, type: site.type || 'private'} : {id:'', indexer, name:name || '', address:'',
    type:'private', timeout:15, interval:2, enabled:true, categories:{}, missingInJackett:false};
  mapping.value = Object.entries(draft.value.categories).map(([k,v])=>k+'='+v).join('\n');
}
function save(site: Site, editing=false) {
  return run(async ()=>{
    if (editing) {
      const entries = mapping.value.split('\n').filter(s=>s.trim()).map(s=>{
        if (!/^\d+=.+/.test(s)) throw new Error('invalid');
        return [s.split('=')[0],s.slice(s.indexOf('=')+1)];
      });
      site.categories = Object.fromEntries(entries);
    }
    await pt(site.id ? 'sites/'+site.id : 'sites', site, site.id ? 'PUT' : 'POST');
    draft.value = undefined;
    sites.value = await pt('sites');
    ptSearch.reset();
    message.value = t('pt.saved');
  });
}
function remove(site:Site) {
  if (confirm(t('pt.delete'))) void run(async ()=>{
    await pt('sites/'+site.id, {}, 'DELETE');
    sites.value = await pt('sites');
    ptSearch.reset();
  });
}
function bulk(action: 'enable' | 'disable' | 'delete', ids: string[]) {
  if (!ids.length) return;
  if (action === 'delete' && !confirm(t('pt.cleanupMissingConfirm', {count: ids.length}))) return;
  void run(async ()=>{
    const res = await pt<{ok:boolean; affected:number; sites:Site[]}>('sites/bulk', {action, ids});
    sites.value = res.sites;
    if (res.affected > 0) ptSearch.reset();
  });
}
function test(site:Site) {
  void run(async ()=>{
    tests[site.id] = '';
    const res = await pt<{categories:Record<string,string>}>('sites/'+site.id+'/test',{});
    const labels = Object.entries(res.categories).filter(([id])=>+id>=100000);
    if (labels.length) {
      suggestions[site.id] = labels.map(([id,label])=> (+id-100000)+'='+label);
    }
    tests[site.id] = [t('pt.passed'),...(suggestions[site.id] || [])].join(' / ');
  });
}
</script>
<template>
  <section class="card glassmorphic shadow-xl rounded-xl sm:rounded-2xl border border-base-content/10 p-3.5 sm:p-6 flex flex-col gap-4 sm:gap-5 text-sm min-w-0 animate-fadeIn">
    <h2 class="text-base sm:text-lg font-black flex gap-2 items-center">
      <RadioTowerIcon class="w-5 h-5 text-primary shrink-0"/>
      <span>{{ t('pt.sites') }}</span>
    </h2>

    <fieldset :disabled="busy" class="grid gap-3.5 sm:grid-cols-2">
      <label class="grid gap-1.5 sm:col-span-2">
        <span class="font-bold text-xs uppercase opacity-75">Jackett URL</span>
        <input class="input input-bordered w-full rounded-xl bg-base-200 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10 font-mono" v-model.trim="connection.url" :disabled="connection.fixed" placeholder="http://jackett:9117"/>
      </label>
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">Jackett API Key</span>
        <input type="password" autocomplete="new-password" :disabled="connection.managed" class="input input-bordered w-full rounded-xl bg-base-200 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10" v-model="connection.apiKey" :placeholder="connection.hasKey?t('pt.configured'):''"/>
        <span v-if="connection.managed" class="text-xs opacity-65">{{ t('pt.jackettManaged') }}</span>
        <span v-else-if="connection.hasKey" class="inline-flex items-center gap-1.5 text-xs opacity-75 cursor-pointer select-none">
          <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded" v-model="connection.clearapiKey"/> {{ t('pt.clear') }}
        </span>
      </label>
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">TMDB Read Access Token</span>
        <input type="password" autocomplete="new-password" class="input input-bordered w-full rounded-xl bg-base-200 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10" v-model="connection.tmdb" :placeholder="connection.hasTmdb?t('pt.configured'):''"/>
        <span v-if="connection.hasTmdb" class="inline-flex items-center gap-1.5 text-xs opacity-75 cursor-pointer select-none">
          <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded" v-model="connection.cleartmdb"/> {{ t('pt.clear') }}
        </span>
      </label>
      <p class="text-xs opacity-65 sm:col-span-2">{{ t('pt.credentials') }} {{ connection.proxy?t('pt.proxy'):t('pt.jackettDirect') }}</p>
      <button class="btn btn-primary btn-sm h-10 rounded-xl font-bold shadow-lg shadow-primary/20 disabled:shadow-none" @click="run(saveConnection)">{{ t('common.save') }}</button>
      <div class="flex flex-wrap gap-2">
        <button class="btn btn-neutral btn-sm h-10 rounded-xl font-bold flex-1" @click="discover(true)">{{ t('pt.test') }}</button>
        <button class="btn btn-outline btn-sm h-10 rounded-xl font-bold flex-1" @click="discover(false)">{{ t('pt.sync') }}</button>
      </div>
    </fieldset>

    <div role="status" v-if="message || error" class="rounded-xl px-3.5 py-2.5 text-xs sm:text-sm font-semibold border"
         :class="error?'bg-error/10 border-error/25 text-error':'bg-success/10 border-success/25 text-success'">
      {{ error || message }}
    </div>

    <div class="flex flex-col gap-2.5 border-t border-base-content/10 pt-4">
      <div class="flex items-center justify-between gap-2">
        <span class="text-xs font-bold uppercase tracking-wider opacity-65">{{ t('pt.quickAdd') }}</span>
        <span v-if="busy" class="loading loading-spinner loading-xs text-primary"></span>
      </div>
      <div class="flex flex-wrap gap-2">
        <button v-for="f in manualFound" :key="f.indexer" type="button" class="btn btn-neutral btn-sm rounded-xl font-bold gap-1" @click="edit(undefined,f.indexer,f.name)">
          <PlusIcon class="w-3.5 h-3.5"/> {{ f.name }}
        </button>
        <button type="button" class="btn btn-outline btn-sm rounded-xl font-bold gap-1 border-base-content/20" @click="edit()">
          <PlusIcon class="w-3.5 h-3.5"/> {{ t('pt.customJackett') }}
        </button>
      </div>
    </div>

    <form v-if="draft" class="grid sm:grid-cols-2 gap-3.5 p-4 bg-base-200/80 border border-base-content/10 rounded-2xl animate-fadeIn" @submit.prevent="save(draft,true)">
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">{{ t('pt.name') }}</span>
        <input required v-model="draft.name" class="input input-bordered w-full rounded-xl bg-base-100 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10"/>
      </label>
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">Jackett Indexer ID</span>
        <input :disabled="!!draft.id" required v-model="draft.indexer" class="input input-bordered w-full rounded-xl bg-base-100 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10 font-mono"/>
      </label>
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">{{ t('pt.address') }}</span>
        <input v-model="draft.address" class="input input-bordered w-full rounded-xl bg-base-100 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10 font-mono"/>
      </label>
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">{{ t('pt.siteType') }}</span>
        <select v-model="draft.type" class="select select-bordered w-full rounded-xl bg-base-100 focus:outline-none focus:border-primary text-sm h-10 min-h-0 border border-base-content/10">
          <option value="private">{{ t('pt.private') }}</option>
          <option value="semi-private">{{ t('pt.semiPrivate') }}</option>
          <option value="public">{{ t('pt.public') }}</option>
        </select>
      </label>
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">{{ t('pt.interval') }}</span>
        <input type="number" min="1" max="300" required v-model.number="draft.interval" class="input input-bordered w-full rounded-xl bg-base-100 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10"/>
      </label>
      <label class="grid gap-1.5">
        <span class="font-bold text-xs uppercase opacity-75">{{ t('pt.timeoutLabel') }}</span>
        <input type="number" min="2" max="120" required v-model.number="draft.timeout" class="input input-bordered w-full rounded-xl bg-base-100 focus:outline-none focus:border-primary text-sm h-10 px-3.5 border border-base-content/10"/>
      </label>
      <label class="grid gap-1.5 sm:col-span-2">
        <span class="font-bold text-xs opacity-75">{{ t('pt.mapping') }}</span>
        <textarea class="textarea textarea-bordered w-full rounded-xl bg-base-100 focus:outline-none focus:border-primary text-sm border border-base-content/10 font-mono min-h-24" v-model="mapping"/>
      </label>
      <button v-if="suggestions[draft.id]?.length" type="button" class="btn btn-neutral btn-sm rounded-xl font-bold sm:col-span-2" @click="acceptLabels">{{ t('pt.useLabels') }}</button>
      <label class="inline-flex items-center gap-2 cursor-pointer select-none font-bold text-xs">
        <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded" v-model="draft.enabled"/> {{ t('pt.enabled') }}
      </label>
      <div class="flex gap-2 justify-end">
        <button type="button" class="btn btn-neutral btn-sm rounded-xl font-bold" @click="draft=undefined">{{ t('common.cancel') }}</button>
        <button class="btn btn-primary btn-sm rounded-xl font-bold shadow-lg shadow-primary/20 disabled:shadow-none" :disabled="busy">{{ t('common.save') }}</button>
      </div>
    </form>

    <div class="flex flex-col gap-2.5 border-t border-base-content/10 pt-4">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex items-center gap-2">
          <span class="text-xs font-bold uppercase tracking-wider opacity-65">{{ t('pt.configuredSites') }}</span>
          <span class="badge badge-sm bg-base-300 border-none font-bold">{{ sites.length }}</span>
        </div>
        <div v-if="sites.length > 1 || missingSites.length" class="flex flex-wrap items-center gap-1.5">
          <button v-if="missingSites.length" type="button" class="btn btn-warning btn-xs rounded-lg font-bold" :disabled="busy" @click="bulk('delete', missingSites.map(s=>s.id))">
            {{ t('pt.cleanupMissing', { count: missingSites.length }) }}
          </button>
          <button v-if="sites.length > 1" type="button" class="btn btn-ghost btn-xs rounded-lg font-semibold" :disabled="busy" @click="bulk('enable', filteredSites.map(s=>s.id))">
            {{ t('pt.enableAll') }}
          </button>
          <button v-if="sites.length > 1" type="button" class="btn btn-ghost btn-xs rounded-lg font-semibold" :disabled="busy" @click="bulk('disable', filteredSites.map(s=>s.id))">
            {{ t('pt.disableAll') }}
          </button>
        </div>
      </div>

      <div v-if="showListToolbar" class="flex flex-wrap items-center gap-2">
        <label class="flex items-center gap-1.5 bg-base-200/70 border border-base-content/10 rounded-xl px-2.5 h-8 flex-1 min-w-[160px]">
          <SearchIcon class="w-3.5 h-3.5 opacity-50 shrink-0"/>
          <input v-model="siteFilter" class="bg-transparent outline-none text-xs w-full" :placeholder="t('pt.filterSites')"/>
        </label>
        <div class="flex flex-wrap gap-1">
          <button
            v-for="opt in typeFilterOptions"
            :key="opt.value"
            type="button"
            class="btn btn-xs rounded-lg font-semibold"
            :class="typeFilter === opt.value ? 'btn-primary' : 'btn-ghost bg-base-200/60'"
            @click="typeFilter = opt.value"
          >{{ t(opt.label) }}</button>
        </div>
      </div>

      <div v-if="!sites.length && !draft" class="rounded-xl bg-base-200/40 border border-dashed border-base-content/15 px-4 py-6 text-center text-xs opacity-65">
        {{ t('pt.noConfiguredSites') }}
      </div>
      <article v-for="s in filteredSites" :key="s.id" class="rounded-xl bg-base-200/50 border border-base-content/10 p-3.5 transition-colors hover:border-base-content/20" :class="s.missingInJackett ? 'border-warning/40 bg-warning/5' : ''">
        <div class="flex items-center gap-3 flex-wrap">
          <input type="checkbox" class="toggle toggle-success toggle-sm" :aria-label="t('pt.enabled')" :checked="s.enabled" :disabled="busy" @change="save({...s,enabled:!s.enabled})"/>
          <div class="flex flex-col min-w-0 mr-auto">
            <div class="flex items-center gap-2 flex-wrap">
              <strong class="text-sm font-bold">{{ s.name }}</strong>
              <span class="badge badge-sm bg-base-300/80 border border-base-content/10 font-mono text-[11px] opacity-75">{{ s.indexer }}</span>
              <span class="badge badge-sm border-none font-bold text-[10px]" :class="typeBadgeClass(s.type)">{{ typeLabel(s.type) }}</span>
              <span v-if="s.missingInJackett" class="badge badge-sm bg-warning/20 text-warning border-none font-bold text-[10px]">{{ t('pt.missingInJackett') }}</span>
            </div>
            <span v-if="s.address" class="text-[11px] font-mono opacity-55 truncate max-w-sm">{{ s.address }}</span>
          </div>
          <button type="button" class="btn btn-neutral btn-sm rounded-xl font-bold" :disabled="busy" @click="test(s)">{{ t('pt.test') }}</button>
          <button type="button" class="btn btn-ghost btn-sm btn-square rounded-xl" :title="t('pt.edit')" @click="edit(s)"><PencilIcon class="w-4 h-4"/></button>
          <button type="button" class="btn btn-ghost btn-sm btn-square rounded-xl hover:bg-error/15" :title="t('common.remove')" @click="remove(s)"><Trash2Icon class="w-4 h-4 text-error"/></button>
        </div>
        <p v-if="tests[s.id]" class="text-xs mt-2 pt-2 border-t border-base-content/10 break-words text-success font-medium">{{ tests[s.id] }}</p>
      </article>
    </div>

    <small class="opacity-55 text-[11px]">This product uses the TMDB API but is not endorsed or certified by TMDB.</small>
  </section>
</template>
