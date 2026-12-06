import { cva } from "class-variance-authority";

export { default as Badge } from "./Badge.vue";

// Status and verdict pills: default (accent), secondary (neutral), outline, destructive, the verdict set yes / maybe /
// no (text and fill pairs that pass 4.5:1 in light and dark) and simulated for the "Simulated" label.
export const badgeVariants = cva(
  "focus-ring inline-flex w-fit shrink-0 items-center justify-center gap-1 overflow-hidden whitespace-nowrap rounded-full border px-2 py-0.5 text-caption font-medium transition-[color,background-color] [&>svg]:pointer-events-none [&>svg]:size-3",
  {
    variants: {
      variant: {
        default: "border-transparent bg-primary text-primary-foreground [a&]:hover:bg-primary/90",
        secondary: "border-transparent bg-secondary text-secondary-foreground [a&]:hover:bg-accent",
        outline: "border-border text-foreground [a&]:hover:bg-accent [a&]:hover:text-accent-foreground",
        destructive: "border-transparent bg-destructive text-destructive-foreground [a&]:hover:bg-destructive/90",
        yes: "border-transparent bg-yes-bg text-yes",
        maybe: "border-transparent bg-maybe-bg text-maybe",
        no: "border-transparent bg-no-bg text-no",
        simulated: "border-warm/50 bg-transparent text-warm",
      },
    },
    defaultVariants: { variant: "default" },
  },
);
