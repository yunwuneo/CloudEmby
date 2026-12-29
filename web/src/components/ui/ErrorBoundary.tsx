import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertTriangle, RefreshCw } from 'lucide-react';
import { Button } from './Button';

interface State {
  hasError: boolean;
  message: string;
}

export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { hasError: false, message: '' };

  static getDerivedStateFromError(error: Error): State {
    return {
      hasError: true,
      message: error.message || '页面渲染出现未预期异常',
    };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Intentionally suppress noisy console leaks; error UI displays sanitized message.
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex min-h-screen items-center justify-center bg-canvas p-6">
          <div className="w-full max-w-md rounded-xl border border-border-default bg-surface p-6 text-center shadow-md">
            <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-xl border border-status-danger-border bg-status-danger-bg text-status-danger-text">
              <AlertTriangle className="h-5 w-5" strokeWidth={1.75} />
            </div>
            <h1 className="text-[16px] font-semibold text-ink-primary">控制台渲染异常</h1>
            <p className="mt-1.5 text-[12.5px] text-ink-secondary break-words">
              {this.state.message}
            </p>
            <div className="mt-5 flex justify-center gap-2">
              <Button
                variant="secondary"
                onClick={() => this.setState({ hasError: false, message: '' })}
              >
                重试渲染
              </Button>
              <Button
                variant="primary"
                icon={<RefreshCw className="h-3.5 w-3.5" />}
                onClick={() => window.location.reload()}
              >
                刷新页面
              </Button>
            </div>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
