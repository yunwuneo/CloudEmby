import { useEffect, useState } from 'react';
import { Film, Tv } from 'lucide-react';
import type { MediaItemType } from '../../types/admin';
import { cn } from '../../lib/cn';

interface MediaPosterProps {
  src: string | null;
  title: string;
  itemType: MediaItemType;
  size?: 'xs' | 'sm' | 'lg' | 'fill';
  className?: string;
}

const dimClasses = {
  xs: 'h-[42px] w-[28px] rounded-[4px]',
  sm: 'h-[52px] w-[36px] rounded-md',
  lg: 'h-[108px] w-[72px] rounded-lg',
  fill: 'aspect-[2/3] w-full rounded-lg',
};

const iconClasses = {
  xs: 'h-3.5 w-3.5',
  sm: 'h-4 w-4',
  lg: 'h-5 w-5',
  fill: 'h-6 w-6',
};

export function MediaPoster({
  src,
  title,
  itemType,
  size = 'sm',
  className,
}: MediaPosterProps) {
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  const Icon = itemType === 'Series' ? Tv : Film;

  if (!src || failed) {
    return (
      <div
        aria-hidden="true"
        className={cn(
          'flex shrink-0 items-center justify-center border border-border-subtle bg-surface-subtle text-ink-disabled',
          dimClasses[size],
          className,
        )}
      >
        <Icon className={iconClasses[size]} strokeWidth={1.65} />
      </div>
    );
  }

  return (
    <img
      src={src}
      alt={title}
      loading="lazy"
      onError={() => setFailed(true)}
      className={cn(
        'shrink-0 border border-border-subtle bg-surface-subtle object-cover',
        dimClasses[size],
        className,
      )}
    />
  );
}
