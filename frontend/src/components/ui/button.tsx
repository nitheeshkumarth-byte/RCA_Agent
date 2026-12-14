import { Slot } from "@radix-ui/react-slot";
import { cva } from "class-variance-authority";
import type { ComponentProps } from "react";
const style = cva(
  "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition-colors disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "bg-teal-700 text-white hover:bg-teal-800",
        outline:
          "border border-slate-300 bg-white text-slate-700 hover:bg-slate-50",
        danger: "bg-rose-50 text-rose-700",
      },
    },
    defaultVariants: { variant: "default" },
  },
);
export function Button({
  asChild,
  variant,
  ...props
}: ComponentProps<"button"> & {
  asChild?: boolean;
  variant?: "outline" | "danger" | "default";
}) {
  const Component = asChild ? Slot : "button";
  return <Component className={style({ variant })} {...props} />;
}
