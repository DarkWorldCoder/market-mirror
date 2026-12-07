<template>
  <Pagination
    v-if="total"
    v-slot="{ page: current }"
    as="div"
    role="group"
    class="ws-result-pager"
    :aria-label="ariaLabel || `${label} pages`"
    :total="total"
    :items-per-page="size"
    :page="page + 1"
    :sibling-count="1"
    show-edges
    @update:page="(p) => $emit('update:page', p - 1)"
  >
    <span class="ws-result-pager-range">{{ Math.min(total, page * size + 1) }}–{{ Math.min(total, (page + 1) * size) }} of {{ total }} {{ label }}</span>
    <PaginationContent v-if="total > size" v-slot="{ items }" class="ws-result-pager-pages">
      <PaginationPrevious size="sm" :aria-label="`Previous ${label}`" />
      <template v-for="(item, i) in items" :key="i">
        <PaginationItem v-if="item.type === 'page'" :value="item.value" :is-active="item.value === current" size="icon-sm" :aria-label="`Page ${item.value}`">{{ item.value }}</PaginationItem>
        <PaginationEllipsis v-else :index="i" />
      </template>
      <PaginationNext size="sm" :aria-label="`Next ${label}`" />
    </PaginationContent>
  </Pagination>
</template>
<script setup>
// Page through a long list. Keeps the old API (0-based page, v-model:page) on top of the shared Pagination.
// A group, not a nav landmark: one list can show a pager above and below without two identical landmarks.
import { Pagination, PaginationContent, PaginationEllipsis, PaginationItem, PaginationNext, PaginationPrevious } from '@/components/ui/pagination'
defineProps({ page: { type: Number, default: 0 }, size: { type: Number, default: 30 }, total: { type: Number, default: 0 }, label: { type: String, default: 'items' }, ariaLabel: { type: String, default: '' } })
defineEmits(['update:page'])
</script>
<style scoped>
.ws-result-pager { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 12px; padding: 12px 0; font-size: var(--text-caption); color: var(--muted); }
.ws-result-pager-range { font-variant-numeric: tabular-nums; }
.ws-result-pager :deep(.ws-result-pager-pages) { flex-wrap: wrap; gap: 4px; }
</style>
