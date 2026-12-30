<script setup lang="ts">
import { FilmIcon } from 'lucide-vue-next';
import { ref, onMounted, onBeforeUnmount } from 'vue';
import type { Group } from '@/utils/ptResults';
import { appApiPath } from '@/services/api';
import { useI18n } from '@/i18n/useI18n';
const { t } = useI18n();
defineProps<{group:Group}>();
const emit = defineEmits<{visible:[]}>();
const el = ref<HTMLElement>();
const expanded = ref(false);
const failed = ref(false);
let observer:IntersectionObserver | undefined;
onMounted(()=>{
  if (!window.IntersectionObserver) return emit('visible');
  observer = new IntersectionObserver(entries=>{
    if (entries.some(e=>e.isIntersecting)) {
      observer?.disconnect();
      emit('visible');
    }
  }, {rootMargin:'350px'});
  observer.observe(el.value!);
});
onBeforeUnmount(()=>observer?.disconnect());
</script>
<template>
  <header ref="el" class="flex gap-3 sm:gap-5 p-3.5 sm:p-5 items-start sm:items-center bg-gradient-to-r from-primary/10 via-base-100 to-secondary/5">
    <div class="w-16 sm:w-24 aspect-[2/3] shadow-lg ring-1 ring-base-content/10 bg-gradient-to-br from-primary/25 to-secondary/20 rounded-xl shrink-0 grid place-items-center overflow-hidden">
      <img v-if="group.media?.poster && !failed" :src="appApiPath('pt/posters/'+group.media.poster)" @error="failed=true" alt="" class="object-cover w-full h-full"/>
      <FilmIcon v-else class="text-primary/60 w-7 h-7 sm:w-8 sm:h-8"/>
    </div>
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap gap-2 items-center text-[11px] sm:text-xs mb-1">
        <span class="badge badge-primary badge-sm font-bold">{{ t('pt.'+group.rows[0]?.category) }}</span>
        <span class="opacity-70 font-semibold">{{ group.media?.year || group.year }} · {{ group.rows.length }} {{ t('pt.count') }}</span>
      </div>
      <h2 class="text-base sm:text-xl tracking-tight mt-1 break-words font-black leading-snug">{{ group.media?.title || group.title }}</h2>
      <p class="max-w-4xl mt-1.5 text-xs sm:text-sm leading-relaxed opacity-75" :class="!expanded && 'line-clamp-2 sm:line-clamp-3'">{{ group.media?.overview || t('pt.intro') }}</p>
      <button v-if="group.media?.overview" type="button" class="btn btn-link btn-xs px-0 text-primary no-underline hover:underline" @click="expanded=!expanded">{{ t(expanded?'pt.hide':'pt.expand') }}</button>
    </div>
  </header>
</template>
