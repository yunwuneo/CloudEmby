import { AlertCircle, RefreshCw } from 'lucide-react';
import { getErrorMessage } from '../../lib/api-client';
import { Button } from './Button';

export function QueryErrorState({
  error,
  onRetry,
  title = '加载失败',
}: {
  error: unknown;
  onRetry: () => void;
  title?: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-14 text-center">
      <AlertCircle className="mb-3 h-6 w-6 text-status-danger-text" strokeWidth={1.65} />
      <p className="text-[13.5px] font-medium text-ink-primary">{title}</p>
      <p className="mt-1 max-w-sm text-[12.5px] leading-[18px] text-ink-muted">
        {getErrorMessage(error, '暂时无法获取数据，请重试。')}
      </p>
      <Button
        variant="secondary"
        size="sm"
        className="mt-4"
        icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />}
        onClick={onRetry}
      >
        重试
      </Button>
    </div>
  );
}
