import { cn } from '../../lib/cn';

export function BrandMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 28 28"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={cn('h-6 w-6 shrink-0 text-accent', className)}
      aria-hidden="true"
    >
      <rect
        x="1"
        y="1"
        width="26"
        height="26"
        rx="7"
        fill="currentColor"
        fillOpacity="0.12"
        stroke="currentColor"
        strokeOpacity="0.32"
        strokeWidth="1.25"
      />
      <path d="M10.2 8.2L20.4 14L10.2 19.8V8.2Z" fill="currentColor" />
      <path
        d="M7.6 21.8C12 23.7 16.9 23.5 20.8 20.8"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeOpacity="0.8"
      />
    </svg>
  );
}
