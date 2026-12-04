import { cva } from "class-variance-authority";

export { default as Button } from "./Button.vue";

// One button for the workspace. Variants: default (the one primary action on a page), secondary, outline, ghost,
// destructive, link. Sizes: sm 32 px, default 36 px, lg 40 px, icon 36 px, icon-sm 32 px, icon-lg 40 px.
// Every size gets a 44 px hit area on touch screens (touch-target) and the shared focus ring (focus-ring).
export const buttonVariants = cva(
  "focus-ring touch-target inline-flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-md text-label font-medium transition-[color,background-color,border-color,box-shadow] cursor-pointer disabled:pointer-events-none disabled:opacity-50 aria-invalid:border-destructive [&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
  {
    variants: {
      variant: {
        default: "bg-primary text-primary-foreground hover:bg-primary/90",
        secondary: "bg-secondary text-secondary-foreground hover:bg-accent hover:text-accent-foreground",
        outline: "border border-input bg-card text-foreground shadow-xs hover:bg-accent hover:text-accent-foreground",
        ghost: "text-foreground hover:bg-accent hover:text-accent-foreground",
        destructive: "bg-destructive text-destructive-foreground hover:bg-destructive/90",
        link: "text-primary underline-offset-4 hover:underline",
      },
      size: {
        default: "h-9 px-4 has-[>svg]:px-3",
        sm: "h-8 gap-1.5 px-3 has-[>svg]:px-2.5",
        lg: "h-10 px-6 text-body has-[>svg]:px-4",
        icon: "size-9",
        "icon-sm": "size-8",
        "icon-lg": "size-10",
      },
    },
    // a link reads as text: no fixed height or side padding, whatever the size
    compoundVariants: [{ variant: "link", class: "h-auto px-0 has-[>svg]:px-0" }],
    defaultVariants: { variant: "default", size: "default" },
  },
);
