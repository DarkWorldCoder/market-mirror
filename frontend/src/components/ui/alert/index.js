import { cva } from "class-variance-authority";

export { default as Alert } from "./Alert.vue";
export { default as AlertDescription } from "./AlertDescription.vue";
export { default as AlertTitle } from "./AlertTitle.vue";

// Inline messages: default (neutral note), destructive (an error with a way out, such as Retry), warning
// (a caveat or a weak result) and success. Colours are the verdict tokens, so text passes 4.5:1 on its fill.
export const alertVariants = cva(
  "relative grid w-full grid-cols-[0_1fr] items-start gap-y-0.5 rounded-lg border px-4 py-3 text-label has-[>svg]:grid-cols-[calc(var(--spacing)*4)_1fr] has-[>svg]:gap-x-3 [&>svg]:size-4 [&>svg]:translate-y-0.5 [&>svg]:text-current",
  {
    variants: {
      variant: {
        default: "border-border bg-card text-card-foreground",
        destructive: "border-no/30 bg-no-bg text-no *:data-[slot=alert-description]:text-no",
        warning: "border-maybe/30 bg-maybe-bg text-maybe *:data-[slot=alert-description]:text-maybe",
        success: "border-yes/30 bg-yes-bg text-yes *:data-[slot=alert-description]:text-yes",
      },
    },
    defaultVariants: { variant: "default" },
  },
);
