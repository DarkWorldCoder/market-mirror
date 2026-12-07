import { clsx } from 'clsx'
import { extendTailwindMerge } from 'tailwind-merge'

// cn() for the component kit. tailwind-merge does not know the type scale in design-system.css, so without this it
// reads text-label or text-body as a text colour and drops it next to text-primary-foreground (or the reverse).
// lib/utils.js (the shadcn CLI utils alias) re-exports this cn, so app code and new CLI components use it too.
export const TYPE_SCALE = ['caption', 'label', 'body', 'lead', 'title', 'section', 'page']
const twMerge = extendTailwindMerge({ extend: { theme: { text: TYPE_SCALE } } })

export function cn(...inputs) { return twMerge(clsx(inputs)) }
