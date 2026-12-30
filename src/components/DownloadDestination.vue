<script setup lang="ts">
import { computed } from 'vue';
import CustomSelect from './CustomSelect.vue';
import { useI18n } from '@/i18n/useI18n';
const { t } = useI18n();
const category = defineModel<string>('category', { required: true });
const savepath = defineModel<string>('savepath', { required: true });
defineProps<{
  autoTMM: boolean;
  addCategoryOptions: {value:string; label:string}[];
  categoryPathsOptions: {value:string; label:string}[];
}>();
const isUnset = computed(() => category.value === '\u0000');
const hasCategory = computed(() => Boolean(category.value) && !isUnset.value);
</script>
<template>
  <!-- Category selection -->
  <div class="form-control w-full">
    <label class="label font-bold text-xs uppercase opacity-75">{{ t('dashboard.category') }}</label>
    <CustomSelect v-model="category" :options="addCategoryOptions" />
  </div>

  <!-- Save Path Directory selection (Conditional based on Category) -->
  <!-- 0. Unset placeholder (PT unmatched category not yet chosen) -->
  <div v-if="isUnset" class="form-control w-full">
    <label class="label font-bold text-xs uppercase opacity-75">{{ t('dashboard.savePath') }}</label>
    <div class="h-10 sm:h-11 flex items-center px-3.5 text-xs opacity-55 bg-base-200/50 border border-dashed border-base-content/15 rounded-xl select-none">
      {{ t('pt.selectCategoryFirst') }}
    </div>
  </div>

  <!-- 1. Category selected and has paths: show custom select -->
  <div v-else-if="hasCategory && categoryPathsOptions.length > 0" class="form-control w-full">
    <label class="label font-bold text-xs uppercase opacity-75">{{ t('dashboard.savePath') }}</label>
    <CustomSelect v-model="savepath" :options="categoryPathsOptions" :disabled="autoTMM" />
  </div>

  <!-- 2. Category selected but has NO paths: show info block -->
  <div v-else-if="hasCategory && categoryPathsOptions.length === 0" class="form-control w-full">
    <label class="label font-bold text-xs uppercase opacity-75">{{ t('dashboard.savePath') }}</label>
    <div
      v-if="autoTMM"
      class="bg-info/10 border border-info/20 rounded-xl px-3.5 py-2.5 text-xs text-info leading-snug animate-fadeIn text-left"
    >
      {{ t('pt.auto') }}
    </div>
    <div
      v-else
      class="p-3.5 bg-warning/10 border border-warning/20 rounded-xl text-xs text-warning leading-snug animate-fadeIn text-left"
    >
      {{ t('dashboard.noPathConfigured') }}
    </div>
  </div>

  <!-- 3. No Category selected (Unclassified): show text input for manual entry -->
  <div v-else class="form-control w-full animate-fadeIn">
    <label class="label font-bold text-xs uppercase opacity-75">{{ t('dashboard.manualPath') }}</label>
    <input
      v-model="savepath"
      type="text"
      :disabled="autoTMM"
      :placeholder="t('dashboard.manualPathPlaceholder')"
      class="input input-bordered w-full rounded-xl bg-base-200 focus:outline-none focus:border-primary text-sm h-10 min-h-[40px] px-3 border border-base-content/10 disabled:opacity-50"
    />
    <p class="text-[10px] opacity-50 mt-1">{{ t('dashboard.unclassifiedTip') }}</p>
  </div>
</template>
