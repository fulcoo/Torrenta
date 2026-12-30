<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref } from 'vue';
import {
  DownloadIcon,
  XIcon,
  AlertTriangleIcon,
  CheckCircle2Icon,
  RefreshCwIcon,
} from 'lucide-vue-next';
import { pt, type Row } from '@/services/ptApi';
import { useAppStore } from '@/stores/app';
import { useTorrentStore } from '@/stores/torrent';
import { useI18n } from '@/i18n/useI18n';
import { sizeLabel, promotion } from '@/utils/ptResults';
import DownloadDestination from '@/components/DownloadDestination.vue';

const props = defineProps<{rows:Row[]}>();
const emit = defineEmits<{
  close: [];
  added: [row: Row, hash: string];
  done: [summary: { added: number; duplicate: number }];
}>();
interface Match { id:string; duplicate:boolean; matchedCategory:string | null }
interface Item extends Match { row:Row; category:string; savepath:string; status:string; warning?:boolean }
interface Receipt {status:string; hash:string; path?:string; category?:string}
const app = useAppStore();
const torrent = useTorrentStore();
const {t} = useI18n();
const auto = ref(app.autoTMM);
const paused = ref(app.doNotStart);
const top = ref(app.addToTopOfQueue);
const items = ref<Item[]>([]);
const busy = ref(true);
const error = ref('');
const unset = '\u0000';
const cats = ref<Record<string,string>>({});
const options = computed(()=>[{value:unset,label:t('pt.select'), disabled:true},
  {value:'',label:t('dashboard.noCategory')}, ...Object.keys(cats.value).map(value=>({value,label:value}))]);
let planId = '';
const cancelled = ref(false);
const normPath = (p: string) => p.replace(/[\\/]+$/, '');
function paths(category:string) {
  const remote = Object.hasOwn(cats.value,category) ? cats.value[category] || '' : '';
  const local = app.categoryConfigs.find(c=>c.name===category)?.paths || [];
  const paths = [...new Set([remote,...local].filter(Boolean))].map(value=>({value,label:value}));
  if (!remote && paths.length) paths.unshift({value:'',label:t('pt.default')});
  return paths;
}
function select(item:Item, category:string) {
  item.category = category;
  // Legacy local bindings have no downloader identity. Only preselect live paths.
  item.savepath = Object.hasOwn(cats.value,category) ? cats.value[category] || '' : '';
}
function problem(e:unknown) {
  return e instanceof Error && /^\w+$/.test(e.message) ? e.message : 'failed';
}
onMounted(async()=>{
  try {
    const plan = await pt<{planId:string;categories:Record<string,string>;items:Match[]}>('downloads/prepare',
      {resultIds: props.rows.map(r=>r.id)});
    cats.value = plan.categories;
    planId = plan.planId;
    const fallback = app.defaultCategory && Object.hasOwn(cats.value, app.defaultCategory)
      ? app.defaultCategory
      : unset;
    items.value = plan.items.map((m,i)=>{
      const item = {...m,row:props.rows[i]!,category:unset,savepath:'',status:m.duplicate?'duplicate':''};
      select(item, m.matchedCategory ?? fallback);
      if (m.duplicate && item.row.infoHash) emit('added',item.row,item.row.infoHash);
      return item;
    });
  } catch(e) { error.value = problem(e); }
  finally { busy.value = false; }
});
onBeforeUnmount(()=>{ cancelled.value = true; });
const ready = computed(()=>items.value.filter(i=>!i.status && i.category!==unset));
async function submit() {
  if (busy.value) return;
  busy.value = true;
  cancelled.value = false;
  const queue = [...ready.value];
  for (const item of queue) {
    if (cancelled.value) { item.status='cancelled'; continue; }
    item.status = 'waiting';
    const {id,category,savepath} = item;
    try {
      const result = await pt<Receipt>('downloads/confirm',{planId,id,category,savepath,autoTMM:auto.value,
        paused:paused.value,addToTopOfQueue:top.value});
      apply(item,result);
    } catch(e) { item.status = e instanceof TypeError ? 'pending' : problem(e); }
  }
  busy.value = false;
  const allDone = items.value.length > 0 && items.value.every(i => ['added', 'duplicate'].includes(i.status) && !i.warning);
  if (allDone) {
    const addedCount = items.value.filter(i => i.status === 'added').length;
    const duplicateCount = items.value.filter(i => i.status === 'duplicate').length;
    emit('done', { added: addedCount, duplicate: duplicateCount });
    emit('close');
  }
}
function isRetryable(status: string) {
  return Boolean(status) && !['added', 'duplicate', 'waiting', 'pending'].includes(status);
}
function retryItem(item: Item) {
  item.status = '';
  item.warning = false;
  if (!busy.value && item.category !== unset) {
    void submit();
  }
}
function apply(item:Item, result:Receipt) {
  item.status = result.status;
  if (['added','duplicate'].includes(result.status)) {
    if (result.category != null) {
      item.warning = result.category !== item.category ||
        !!(!auto.value && item.savepath && result.path && normPath(result.path) !== normPath(item.savepath));
    }
    emit('added',item.row,result.hash);
    torrent.triggerSyncLoop();
  }
}
async function check(item:Item) {
  try { apply(item,await pt<Receipt>('downloads/status',{planId,id:item.id})); }
  catch(e) { error.value = problem(e); }
}
function promoLabel(row: Row) {
  const raw = promotion(row, Date.now() / 1000);
  if (!/^[A-Za-z]+$/.test(raw) || raw === 'Free') return raw;
  const value = t('pt.' + raw);
  return value === 'pt.' + raw ? raw : value;
}
function categoryChip(row: Row) {
  if (row.originalCategory) return `${t('pt.original')}: ${row.originalCategory}`;
  if (row.indexerCategory) return `${t('pt.index')}: ${row.indexerCategory}`;
  if (row.category) return `${t('pt.category')}: ${t('pt.' + row.category)}`;
  return `${t('pt.original')}: —`;
}
</script>
<template>
  <dialog open class="modal modal-open bg-black/60 backdrop-blur-sm z-50" @click.self="!(busy && items.length) && emit('close')">
    <div class="modal-box max-w-2xl w-[95vw] sm:w-full bg-base-100 border border-base-content/10 rounded-2xl shadow-2xl p-0 flex flex-col max-h-[90vh] overflow-hidden">
      <!-- Pinned Header -->
      <header class="flex items-center justify-between gap-3 px-4 sm:px-6 py-4 border-b border-base-content/10 bg-base-100 shrink-0">
        <div class="flex items-center gap-3 min-w-0">
          <div class="h-9 w-9 sm:h-10 sm:w-10 rounded-xl bg-gradient-to-tr from-primary to-secondary text-primary-content shadow-lg shadow-primary/20 flex items-center justify-center shrink-0">
            <DownloadIcon class="w-4 h-4 sm:w-5 sm:h-5"/>
          </div>
          <div class="min-w-0">
            <div class="flex items-center gap-2">
              <h2 class="text-base sm:text-lg font-black tracking-tight truncate">{{ t('pt.confirm') }}</h2>
              <span class="badge badge-sm bg-base-300 border-none font-bold tabular-nums">{{ rows.length }}</span>
            </div>
            <p class="text-[11px] sm:text-xs opacity-60 truncate">{{ t('pt.target') }} · qBittorrent</p>
          </div>
        </div>
        <button
          type="button"
          class="btn btn-ghost btn-sm btn-circle shrink-0"
          :disabled="busy && items.length > 0"
          :aria-label="t('common.close')"
          @click="emit('close')"
        >
          <XIcon class="w-4 h-4"/>
        </button>
      </header>

      <!-- Scrollable Body -->
      <div class="flex-1 overflow-y-auto px-4 sm:px-6 py-4 space-y-3.5 pb-28">
        <!-- Options Card -->
        <fieldset :disabled="busy" class="bg-base-200/60 border border-base-content/10 rounded-xl p-3 flex flex-col gap-2">
          <div class="flex gap-x-4 gap-y-2 flex-wrap text-xs font-semibold">
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded" v-model="auto"/>
              <span>{{ t('dashboard.autoTMM') }}</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded" v-model="paused"/>
              <span>{{ t('dashboard.startPaused') }}</span>
            </label>
            <label class="inline-flex items-center gap-1.5 cursor-pointer select-none">
              <input type="checkbox" class="checkbox checkbox-primary checkbox-xs rounded" v-model="top"/>
              <span>{{ t('dashboard.addToTopOfQueue') }}</span>
            </label>
          </div>
          <p class="text-[11px] opacity-55">{{ t('pt.preview') }}</p>
        </fieldset>

        <!-- Error Alert -->
        <div v-if="error" class="bg-error/10 border border-error/25 text-error rounded-xl px-3.5 py-2.5 text-xs font-semibold flex items-center gap-2">
          <AlertTriangleIcon class="w-4 h-4 shrink-0"/>
          <span>{{ t('pt.'+error) }}</span>
        </div>

        <!-- Initial Loading -->
        <div v-if="busy && !items.length" class="py-10 flex flex-col items-center justify-center gap-2 text-xs opacity-65">
          <span class="loading loading-spinner loading-md text-primary"></span>
        </div>

        <!-- Item Cards -->
        <fieldset :disabled="busy" class="space-y-3">
          <article
            v-for="item in items"
            :key="item.id"
            class="rounded-xl bg-base-200/40 border border-base-content/10 p-3.5 sm:p-4 flex flex-col gap-2.5"
          >
            <!-- Item Header -->
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0 flex-1 space-y-1">
                <div class="flex items-center gap-2 flex-wrap">
                  <span class="badge badge-sm bg-secondary/15 text-secondary border-none font-bold shrink-0">{{ item.row.siteName }}</span>
                  <span v-if="item.matchedCategory" class="badge badge-sm bg-success/15 text-success border-none font-bold shrink-0">
                    {{ t('pt.matched') }} · {{ item.matchedCategory }}
                  </span>
                </div>
                <strong class="block text-xs sm:text-sm font-bold leading-snug break-words">{{ item.row.title }}</strong>
              </div>
              <button
                v-if="!item.status"
                type="button"
                class="btn btn-ghost btn-xs rounded-lg text-base-content/60 hover:text-error hover:bg-error/10 shrink-0"
                @click="item.status='cancelled'"
              >
                {{ t('common.cancel') }}
              </button>
            </div>

            <!-- Metadata Chips -->
            <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span v-if="item.row.siteType === 'public'" class="rounded-md bg-info/15 text-info px-2 py-0.5 font-bold">{{ t('pt.public') }}</span>
              <span v-if="item.row.downloadType === 'magnet'" class="rounded-md bg-accent/15 text-accent px-2 py-0.5 font-bold">{{ t('pt.magnet') }}</span>
              <span class="rounded-md bg-base-300/70 px-2 py-0.5 font-bold tabular-nums">{{ sizeLabel(item.row.size) }}</span>
              <span
                class="rounded-md px-2 py-0.5 font-bold"
                :class="promoLabel(item.row).includes('Free') ? 'bg-success/15 text-success' : 'bg-base-300/70 opacity-80'"
              >
                {{ promoLabel(item.row) }}
              </span>
              <span class="rounded-md bg-base-300/70 px-2 py-0.5 opacity-75">
                {{ categoryChip(item.row) }}
              </span>
              <span class="opacity-50 tabular-nums ml-auto hidden sm:inline">
                {{ new Date(item.row.fetchedAt*1000).toLocaleString() }}
              </span>
            </div>

            <!-- Status / Warning Banners -->
            <div
              v-if="item.status"
              class="rounded-lg px-3 py-2 text-xs font-bold flex items-center justify-between gap-2"
              :class="item.status==='added' ? 'bg-success/10 text-success border border-success/20' : 'bg-warning/10 text-warning border border-warning/20'"
            >
              <div class="flex items-center gap-1.5 min-w-0">
                <CheckCircle2Icon v-if="item.status==='added'" class="w-4 h-4 shrink-0"/>
                <AlertTriangleIcon v-else class="w-4 h-4 shrink-0"/>
                <span>{{ t('pt.'+item.status) }}</span>
              </div>
              <button v-if="item.status==='pending'" type="button" class="btn btn-xs btn-ghost rounded-lg gap-1" @click="check(item)">
                <RefreshCwIcon class="w-3 h-3"/>
                {{ t('pt.refresh') }}
              </button>
              <button v-else-if="isRetryable(item.status)" type="button" class="btn btn-xs btn-ghost rounded-lg gap-1" @click="retryItem(item)">
                <RefreshCwIcon class="w-3 h-3"/>
                {{ t('pt.retry') }}
              </button>
            </div>
            <div v-if="item.warning" class="rounded-lg px-3 py-1.5 bg-warning/10 border border-warning/20 text-warning text-xs font-semibold flex items-center gap-1.5">
              <AlertTriangleIcon class="w-3.5 h-3.5 shrink-0"/>
              <span>{{ t('pt.pathChanged') }}</span>
            </div>

            <!-- Destination Block -->
            <div v-if="!item.status" class="pt-1 border-t border-base-content/10 flex flex-col gap-2">
              <p v-if="item.category===unset" class="text-warning text-xs font-semibold flex items-center gap-1.5">
                <AlertTriangleIcon class="w-3.5 h-3.5 shrink-0"/>
                <span>{{ t('pt.choose') }}</span>
              </p>
              <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 items-start">
                <DownloadDestination
                  :category="item.category"
                  @update:category="select(item,$event)"
                  v-model:savepath="item.savepath"
                  :auto-t-m-m="auto"
                  :add-category-options="options"
                  :category-paths-options="paths(item.category)"
                />
              </div>
              <small v-if="item.category!==unset && (auto || !item.savepath)" class="text-[11px] opacity-55">
                {{ t(auto?'pt.auto':'pt.default') }}
              </small>
            </div>
          </article>
        </fieldset>
      </div>

      <!-- Pinned Footer -->
      <div class="modal-action m-0 px-4 sm:px-6 py-3.5 border-t border-base-content/10 bg-base-100 flex items-center justify-between gap-2 shrink-0">
        <div class="flex items-center gap-2 text-xs opacity-65">
          <span v-if="busy" class="loading loading-spinner loading-xs text-primary"></span>
          <span v-else-if="ready.length">{{ t('pt.selectedCount', { count: ready.length }) }}</span>
        </div>
        <div class="flex items-center gap-2">
          <button type="button" class="btn btn-neutral btn-sm rounded-xl font-bold" @click="busy && items.length ? cancelled=true : emit('close')">
            {{ t(busy?'common.cancel':'common.close') }}
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm rounded-xl font-bold disabled:shadow-none"
            :class="(busy || !ready.length) ? 'shadow-none' : 'shadow-lg shadow-primary/20'"
            :disabled="busy || !ready.length"
            @click="submit"
          >
            {{ t('pt.confirm') }} ({{ ready.length }})
          </button>
        </div>
      </div>
    </div>
  </dialog>
</template>
