import * as DialogPrimitive from "@radix-ui/react-dialog";
import { cva, type VariantProps } from "class-variance-authority";
import { LoaderCircle, X } from "lucide-react";
import { useEffect, useState, type MouseEvent } from "react";
import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
} from "react";
import { cn } from "../lib/utils";
import { subscribePending, trackPending } from "../lib/pending";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent disabled:pointer-events-none disabled:opacity-50",
  {
    variants: {
      variant: {
        default: "bg-accent text-slate-950 hover:bg-sky-300",
        secondary: "border border-line bg-slate-900 text-slate-100 hover:bg-slate-800",
        ghost: "text-slate-300 hover:bg-slate-800 hover:text-white",
        danger: "bg-rose-500/15 text-rose-300 hover:bg-rose-500/25",
      },
    },
    defaultVariants: { variant: "default" },
  },
);

export function Button({
  className,
  variant,
  onClick,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof buttonVariants>) {
  async function handleClick(event: MouseEvent<HTMLButtonElement>) {
    const result: unknown = onClick?.(event);
    if (
      result
      && typeof (result as Promise<unknown>).then === "function"
    ) {
      await trackPending(result as Promise<unknown>);
    }
  }

  return (
    <button
      className={cn(buttonVariants({ variant }), className)}
      onClick={handleClick}
      {...props}
    />
  );
}

export function PendingOverlay() {
  const [pending, setPending] = useState(false);

  useEffect(() => subscribePending(setPending), []);

  if (!pending) return null;
  return (
    <div
      className="fixed inset-0 z-[100] grid cursor-wait place-items-center bg-slate-950/35 backdrop-blur-[1px]"
      role="status"
      aria-live="polite"
      aria-label="処理中"
    >
      <span className="flex items-center gap-3 rounded-xl border border-line bg-panel/95 px-5 py-3 text-sm text-slate-100 shadow-2xl">
        <LoaderCircle className="h-5 w-5 animate-spin text-accent" />
        処理中…
      </span>
    </div>
  );
}

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "w-full rounded-lg border border-line bg-slate-950/70 px-3 py-2 text-sm text-white outline-none placeholder:text-slate-600 focus:border-accent focus:ring-1 focus:ring-accent",
        className,
      )}
      {...props}
    />
  );
}

export function Select({
  className,
  ...props
}: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select
      className={cn(
        "w-full rounded-lg border border-line bg-slate-950/70 px-3 py-2 text-sm text-white outline-none focus:border-accent focus:ring-1 focus:ring-accent",
        className,
      )}
      {...props}
    />
  );
}

export function Card({ className, children }: { className?: string; children: ReactNode }) {
  return <section className={cn("rounded-xl border border-line bg-panel/80 p-5 shadow-glow", className)}>{children}</section>;
}

export function Modal({
  open,
  onOpenChange,
  title,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  children: ReactNode;
}) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-slate-950/80 backdrop-blur-sm" />
        <DialogPrimitive.Content className="fixed left-1/2 top-1/2 z-50 w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-panel p-6 shadow-2xl">
          <div className="mb-5 flex items-center justify-between">
            <DialogPrimitive.Title className="text-lg font-semibold text-white">{title}</DialogPrimitive.Title>
            <DialogPrimitive.Close asChild>
              <Button variant="ghost" aria-label="閉じる"><X className="h-4 w-4" /></Button>
            </DialogPrimitive.Close>
          </div>
          {children}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export function Field({
  label,
  children,
}: {
  label: string;
  children: ReactNode;
}) {
  return (
    <label className="block space-y-2 text-sm text-slate-300">
      <span>{label}</span>
      {children}
    </label>
  );
}
