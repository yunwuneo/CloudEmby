import { useEffect, useState } from 'react';
import { Clapperboard, Tv } from 'lucide-react';
import type { MediaItemType } from '../../types/admin';
import { cn } from '../../lib/cn';

interface MediaPosterProps {
  src: string | null;
  title: string;
  itemType: MediaItemType;
  size?: 'sm' | 'lg';
  className?: string;
}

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

  const dim = size === 'lg' ? 'h-[108px] w-[72px] rounded-lg' : 'h-[52px] w-[36px] rounded-md';
  const Icon = itemType === 'Series' ? Tv : Clapperboard;

  if (!src || failed) {
    return (
      <div
        aria-hidden="true"
        className={cn(
          'flex shrink-0 flex-col items-center justify-center border border-border-default bg-surface-subtle text-ink-muted',
          dim,
          className,
        )}
      >
        <Icon className={size === 'lg' ? 'h-5 w-5' : 'h-4 w-4'} strokeWidth={1.6} />
        {size === 'lg' && (
          <span className="mt-1 px-1 text-center text-[10px] font-medium text-ink-disabled truncate max-w-full">
            {title.slice(0, 4)}
          </span>
        )}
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
        dim,
        className,
      )}
    />
  );
}
