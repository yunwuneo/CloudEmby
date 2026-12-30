import { useEffect, useState } from 'react';
import { Clapperboard, Tv } from 'lucide-react';
import { fetchAdminBlob } from '../../lib/api-client';
import { cn } from '../../lib/cn';

interface TmdbCandidatePosterProps {
  posterProxyUrl: string | null;
  title: string;
  mediaType: 'movie' | 'tv';
  className?: string;
}

export function TmdbCandidatePoster({
  posterProxyUrl,
  title,
  mediaType,
  className,
}: TmdbCandidatePosterProps) {
  const [objectUrl, setObjectUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!posterProxyUrl) {
      setObjectUrl(null);
      setLoading(false);
      setFailed(false);
      return;
    }

    const controller = new AbortController();
    let createdUrl: string | null = null;
    setObjectUrl(null);
    setLoading(true);
    setFailed(false);

    void fetchAdminBlob(posterProxyUrl, controller.signal)
      .then((blob) => {
        if (controller.signal.aborted) return;
        createdUrl = URL.createObjectURL(blob);
        setObjectUrl(createdUrl);
        setLoading(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setFailed(true);
        setLoading(false);
      });

    return () => {
      controller.abort();
      if (createdUrl) {
        URL.revokeObjectURL(createdUrl);
      }
    };
  }, [posterProxyUrl]);

  const Icon = mediaType === 'tv' ? Tv : Clapperboard;

  if (loading) {
    return (
      <div
        aria-hidden="true"
        className={cn(
          'h-[66px] w-[44px] shrink-0 animate-pulse rounded-md border border-border-subtle bg-surface-subtle',
          className,
        )}
      />
    );
  }

  if (!posterProxyUrl || failed || !objectUrl) {
    return (
      <div
        aria-hidden="true"
        className={cn(
          'flex h-[66px] w-[44px] shrink-0 items-center justify-center rounded-md border border-border-default bg-surface-subtle text-ink-muted',
          className,
        )}
      >
        <Icon className="h-4 w-4" strokeWidth={1.6} />
      </div>
    );
  }

  return (
    <img
      src={objectUrl}
      alt={title}
      onError={() => setFailed(true)}
      className={cn(
        'h-[66px] w-[44px] shrink-0 rounded-md border border-border-subtle bg-surface-subtle object-cover',
        className,
      )}
    />
  );
}
