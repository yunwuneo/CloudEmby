import { cn } from '../../lib/cn';

export function BrandMark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 28 28"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={cn('h-5 w-5 shrink-0 text-accent', className)}
      aria-hidden="true"
    >
      <rect
        x="1"
        y="1"
        width="26"
        height="26"
        rx="7"
        fill="currentColor"
        fillOpacity="0.11"
        stroke="currentColor"
        strokeOpacity="0.28"
        strokeWidth="1.25"
      />
      <path d="M10.4 8.4L20.2 14L10.4 19.6V8.4Z" fill="currentColor" />
      <path
        d="M7.8 21.7C12.1 23.5 16.8 23.3 20.6 20.7"
        stroke="currentColor"
        strokeWidth="1.65"
        strokeLinecap="round"
        strokeOpacity="0.72"
      />
    </svg>
  );
}
