import { cn } from '../../lib/cn';

export function Skeleton({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn('animate-pulse rounded-md bg-surface-hover', className)}
    />
  );
}

export function KpiSkeletonGrid() {
  return (
    <div className="grid grid-cols-2 border-y border-border-subtle divide-y lg:grid-cols-4 lg:divide-y-0 lg:divide-x divide-border-subtle">
      {Array.from({ length: 4 }).map((_, i) => (
        <div key={i} className="space-y-2.5 px-5 py-5">
          <Skeleton className="h-3 w-16" />
          <Skeleton className="h-7 w-14" />
          <Skeleton className="h-3 w-28" />
        </div>
      ))}
    </div>
  );
}
