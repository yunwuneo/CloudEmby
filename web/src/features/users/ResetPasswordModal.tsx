import { useEffect, useState, type FormEvent } from 'react';
import type { UserItem, UserResetPasswordRequest } from '../../types/admin';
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
      title="修改密码"
      description={user ? `${user.username} · ${user.is_admin ? '管理员' : '普通成员'}` : undefined}
      size="sm"
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button
            type="submit"
            form="reset-password-form"
            variant="primary"
            size="sm"
            loading={saving}
          >
            确认修改
          </Button>
        </>
      }
    >
      {user && (
        <form
          id="reset-password-form"
          noValidate
          onSubmit={(e) => void handleSubmit(e)}
          className="space-y-4"
        >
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

          <label className="flex cursor-pointer items-start gap-2.5 border-t border-border-subtle pt-4 text-[12.5px] text-ink-primary">
            <input
              type="checkbox"
              checked={revokeTokens}
              onChange={(e) => setRevokeTokens(e.target.checked)}
              className="mt-0.5 h-3.5 w-3.5 rounded accent-[var(--accent)]"
            />
            <span className="leading-snug">
              同时下线该成员的所有已登录设备
              <span className="mt-0.5 block text-[12px] text-ink-muted">
                推荐勾选，旧设备需使用新密码重新登录。
              </span>
            </span>
          </label>
        </form>
      )}
    </Modal>
  );
}
