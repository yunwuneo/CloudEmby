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
      message: error.message || '页面出现异常，请刷新重试。',
    };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Intentionally suppress noisy console leaks; error UI displays sanitized message.
  }

  render() {
    if (this.state.hasError) {
      return (
        <div className="flex h-screen w-screen items-center justify-center overflow-hidden bg-canvas p-6">
          <div className="w-full max-w-sm text-center">
            <AlertTriangle
              className="mx-auto mb-3 h-6 w-6 text-status-danger-text"
              strokeWidth={1.65}
              aria-hidden="true"
            />
            <h1 className="text-[15px] font-semibold tracking-[-0.015em] text-ink-primary">
              页面加载异常
            </h1>
            <p className="mt-1.5 text-[12.5px] leading-[18px] text-ink-muted break-words">
              {this.state.message}
            </p>
            <div className="mt-5 flex justify-center gap-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => this.setState({ hasError: false, message: '' })}
              >
                重试
              </Button>
              <Button
                variant="primary"
                size="sm"
                icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.65} />}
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
