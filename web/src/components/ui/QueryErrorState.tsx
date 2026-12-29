import { AlertCircle, RefreshCw } from 'lucide-react';
import { getErrorMessage } from '../../lib/api-client';
import { Button } from './Button';

export function QueryErrorState({
  error,
  onRetry,
  title = '数据加载失败',
}: {
  error: unknown;
  onRetry: () => void;
  title?: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-status-danger-border bg-status-danger-bg px-6 py-10 text-center">
      <AlertCircle className="mb-2.5 h-6 w-6 text-status-danger-text" strokeWidth={1.75} />
      <p className="text-[13.5px] font-medium text-ink-primary">{title}</p>
      <p className="mt-1 max-w-md text-[12.5px] text-ink-secondary">
        {getErrorMessage(error, '服务端暂时不可用，请重试')}
      </p>
      <Button
        variant="secondary"
        size="sm"
        className="mt-4"
        icon={<RefreshCw className="h-3.5 w-3.5" />}
        onClick={onRetry}
      >
        重新加载
      </Button>
    </div>
  );
}
