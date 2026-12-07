<script setup lang="ts">
import { computed, useAttrs } from 'vue'
import { cva, type VariantProps } from 'class-variance-authority'
import { Primitive } from 'reka-ui'
import { cn } from '../../lib/utils'

defineOptions({ inheritAttrs: false })
const variants = cva('inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-violet-400 disabled:pointer-events-none disabled:opacity-50', {
  variants: {
    variant: {
      default: 'bg-violet-400 text-[#20172b] hover:bg-violet-300',
      outline: 'border border-[#38353e] bg-[#202024] text-[#efecf2] hover:bg-[#302d34]',
      ghost: 'text-[#a7a4ae] hover:bg-[#26242a] hover:text-white',
    },
    size: { default: 'h-9 px-4', sm: 'h-8 px-3 text-xs', icon: 'size-9' },
  }, defaultVariants: { variant: 'default', size: 'default' },
})
type Props = { variant?: VariantProps<typeof variants>['variant']; size?: VariantProps<typeof variants>['size'] }
const props = withDefaults(defineProps<Props>(), { variant: 'default', size: 'default' })
const attrs = useAttrs()
const classes = computed(() => cn(variants({ variant: props.variant, size: props.size }), attrs.class as string))
</script>

<template>
  <Primitive as="button" v-bind="attrs" :class="classes"><slot /></Primitive>
</template>
