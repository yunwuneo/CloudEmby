import { useEffect, useState, type FormEvent } from 'react';
import type { UserItem, UserResetPasswordRequest } from '../../types/admin';
import { Badge } from '../../components/ui/Badge';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';
import { Modal } from '../../components/ui/Modal';

interface ResetPasswordModalProps {
  user: UserItem | null;
  saving: boolean;
  onClose: () => void;
  onSubmit: (userId: string, payload: UserResetPasswordRequest) => Promise<void>;
}

export function ResetPasswordModal({
  user,
  saving,
  onClose,
  onSubmit,
}: ResetPasswordModalProps) {
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [revokeTokens, setRevokeTokens] = useState(true);
  const [errors, setErrors] = useState<{ newPassword?: string; confirmPassword?: string }>({});

  useEffect(() => {
    if (!user) {
      setNewPassword('');
      setConfirmPassword('');
      setErrors({});
      return;
    }
    setNewPassword('');
    setConfirmPassword('');
    setRevokeTokens(true);
    setErrors({});
  }, [user]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!user) return;

    const next: { newPassword?: string; confirmPassword?: string } = {};
    if (newPassword.length < 6) {
      next.newPassword = '新密码长度至少为 6 位';
    }
    if (newPassword !== confirmPassword) {
      next.confirmPassword = '两次输入的密码不一致';
    }
    setErrors(next);
    if (Object.keys(next).length > 0) return;

    await onSubmit(user.id, { new_password: newPassword, revoke_tokens: revokeTokens });
  };

  return (
    <Modal
      open={Boolean(user)}
      onClose={saving ? () => undefined : onClose}
      title="重置用户密码"
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button type="submit" form="reset-password-form" variant="primary" loading={saving}>
            确认重置
          </Button>
        </>
      }
    >
      {user && (
        <form id="reset-password-form" noValidate onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <div className="flex items-center gap-2 rounded-lg border border-border-subtle bg-surface-subtle px-3 py-2 text-[12.5px]">
            <span className="text-ink-muted">目标账号：</span>
            <span className="font-medium text-ink-primary">{user.username}</span>
            {user.is_admin && <Badge variant="accent">管理员</Badge>}
          </div>

          <Input
            label="新密码"
            type="password"
            required
            data-autofocus
            autoComplete="new-password"
            value={newPassword}
            onChange={(e) => {
              setNewPassword(e.target.value);
              if (errors.newPassword) setErrors((p) => ({ ...p, newPassword: undefined }));
            }}
            placeholder="至少 6 位字符"
            error={errors.newPassword}
          />

          <Input
            label="确认新密码"
            type="password"
            required
            autoComplete="new-password"
            value={confirmPassword}
            onChange={(e) => {
              setConfirmPassword(e.target.value);
              if (errors.confirmPassword) setErrors((p) => ({ ...p, confirmPassword: undefined }));
            }}
            placeholder="再次输入新密码"
            error={errors.confirmPassword}
          />

          <label className="flex cursor-pointer items-start gap-2.5 rounded-lg border border-border-subtle bg-surface-subtle/50 px-3 py-2.5 text-[12.5px] text-ink-secondary">
            <input
              type="checkbox"
              checked={revokeTokens}
              onChange={(e) => setRevokeTokens(e.target.checked)}
              className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
            />
            <span className="leading-snug">
              同时吊销该用户所有已登录客户端令牌
              <span className="block text-[11.5px] text-ink-muted">
                推荐勾选：强制所有旧会话重新验证新密码。
              </span>
            </span>
          </label>
        </form>
      )}
    </Modal>
  );
}
