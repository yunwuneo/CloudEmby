import { useEffect, useState, type FormEvent } from 'react';
import { Dices } from 'lucide-react';
import type { UserCreateRequest } from '../../types/admin';
import { Modal } from '../../components/ui/Modal';
import { Button } from '../../components/ui/Button';
import { CopyButton } from '../../components/ui/CopyButton';
import { Input } from '../../components/ui/Input';
import { Switch } from '../../components/ui/Switch';

interface UserFormModalProps {
  open: boolean;
  saving: boolean;
  onClose: () => void;
  onSubmit: (payload: UserCreateRequest & { is_active: boolean }) => Promise<void>;
}

function generatePassword(length = 14): string {
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789!@#$%&*';
  const buf = new Uint32Array(length);
  crypto.getRandomValues(buf);
  return Array.from(buf, (n) => alphabet[n % alphabet.length]).join('');
}

export function UserFormModal({ open, saving, onClose, onSubmit }: UserFormModalProps) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [isAdmin, setIsAdmin] = useState(false);
  const [isActive, setIsActive] = useState(true);
  const [errors, setErrors] = useState<{ username?: string; password?: string }>({});

  useEffect(() => {
    if (!open) {
      setPassword('');
      setShowPassword(false);
      setErrors({});
      return;
    }
    setUsername('');
    setPassword('');
    setShowPassword(false);
    setIsAdmin(false);
    setIsActive(true);
    setErrors({});
  }, [open]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const nextErrors: { username?: string; password?: string } = {};
    const trimmed = username.trim();
    if (!trimmed) {
      nextErrors.username = '请输入用户名';
    }
    if (password.length < 6) {
      nextErrors.password = '密码长度至少为 6 位';
    }
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) return;

    await onSubmit({
      username: trimmed,
      password,
      is_admin: isAdmin,
      is_active: isActive,
    });
  };

  return (
    <Modal
      open={open}
      onClose={saving ? () => undefined : onClose}
      title="添加成员"
      description="该账号可用于播放器登录；仅管理员可访问控制台。"
      size="sm"
      footer={
        <>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={saving}>
            取消
          </Button>
          <Button type="submit" form="create-user-form" variant="primary" size="sm" loading={saving}>
            添加成员
          </Button>
        </>
      }
    >
      <form
        id="create-user-form"
        noValidate
        onSubmit={(e) => void handleSubmit(e)}
        className="space-y-4"
      >
        <Input
          label="用户名"
          required
          data-autofocus
          autoComplete="off"
          value={username}
          onChange={(e) => {
            setUsername(e.target.value);
            if (errors.username) setErrors((p) => ({ ...p, username: undefined }));
          }}
          placeholder="例如：alice"
          error={errors.username}
        />

        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor="create-user-password"
              className="text-[12.5px] font-medium text-ink-secondary"
            >
              密码 <span className="text-status-danger-text">*</span>
            </label>
            <div className="flex items-center gap-1.5">
              {password && (
                <CopyButton
                  value={password}
                  size="xs"
                  variant="ghost"
                  ariaLabel="复制密码"
                />
              )}
              <button
                type="button"
                onClick={() => {
                  setPassword(generatePassword());
                  setShowPassword(true);
                  setErrors((p) => ({ ...p, password: undefined }));
                }}
                className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[12px] font-medium text-ink-secondary transition-colors hover:bg-surface-hover hover:text-ink-primary"
              >
                <Dices className="h-3.5 w-3.5" strokeWidth={1.65} />
                随机密码
              </button>
            </div>
          </div>
          <Input
            id="create-user-password"
            type="password"
            showPassword={showPassword}
            onShowPasswordChange={setShowPassword}
            autoComplete="new-password"
            value={password}
            onChange={(e) => {
              setPassword(e.target.value);
              if (errors.password) setErrors((p) => ({ ...p, password: undefined }));
            }}
            placeholder="至少 6 位字符"
            error={errors.password}
          />
        </div>

        <div className="space-y-3.5 border-t border-border-subtle pt-4">
          <Switch
            label="管理员权限"
            description="允许登录控制台并管理网盘、媒体库与成员。"
            checked={isAdmin}
            onChange={setIsAdmin}
          />
          <Switch
            label="立即启用"
            description="停用后该成员将无法登录播放器及控制台。"
            checked={isActive}
            onChange={setIsActive}
          />
        </div>
      </form>
    </Modal>
  );
}
