import { useState } from 'react'
import { Alert, Button, ConfigProvider, Divider, Form, Input, Modal, Space } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import {
  getStandaloneSignInUrl,
  isEmbeddedWebview,
  registerWithEmail,
  resetPasswordByEmail,
  signInWithEmail,
  signInWithGoogle,
} from '../firebase'
import type { LoginMode } from './WorkspaceLogin'

type Credentials = {
  email: string
  displayName?: string
  password?: string
  confirmation?: string
}

export default function FirebaseWorkspaceLogin({ initialMode = 'account', onClose, onSuccess }: {
  initialMode?: LoginMode
  onClose: () => void
  onSuccess: () => void
}) {
  const [form] = Form.useForm<Credentials>()
  const [loginMode, setLoginMode] = useState<'account' | 'register' | 'reset'>(
    initialMode === 'register' || initialMode === 'reset' ? initialMode : 'account',
  )
  const [pending, setPending] = useState(false)
  const [googlePending, setGooglePending] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [showStandaloneLink, setShowStandaloneLink] = useState(() => isEmbeddedWebview())
  const standaloneUrl = getStandaloneSignInUrl()

  const registering = loginMode === 'register'
  const resetting = loginMode === 'reset'

  function switchMode(mode: 'account' | 'register' | 'reset') {
    form.resetFields()
    setError('')
    setNotice('')
    setLoginMode(mode)
  }

  async function handleSubmit(values: Credentials) {
    if (pending || googlePending) return
    setError('')
    setNotice('')

    if (resetting) {
      setPending(true)
      try {
        const res = await resetPasswordByEmail(values.email)
        if (res.ok) {
          setNotice(res.message)
        } else {
          setError(res.message)
        }
      } finally {
        setPending(false)
      }
      return
    }

    const password = values.password ?? ''
    if (registering && password !== (values.confirmation ?? '')) {
      setError('两次输入的密码不一致。')
      return
    }

    setPending(true)
    try {
      const result = registering
        ? await registerWithEmail(values.email, password, values.displayName)
        : await signInWithEmail(values.email, password)
      if (result.user) {
        onSuccess()
        return
      }
      if (result.error) setError(result.error)
    } finally {
      setPending(false)
    }
  }

  async function handleGoogleSignIn() {
    if (pending || googlePending) return
    setGooglePending(true)
    setError('')
    setNotice('')
    try {
      const result = await signInWithGoogle()
      if (result.user) {
        onSuccess()
        return
      }
      if (result.showStandaloneLink) setShowStandaloneLink(true)
      if (result.error) setError(result.error)
    } finally {
      setGooglePending(false)
    }
  }

  return (
    <ConfigProvider locale={zhCN}>
      <Modal
        title={resetting ? '重置密码' : registering ? '注册个人工作台' : '登录个人工作台'}
        open
        footer={null}
        destroyOnClose
        onCancel={onClose}
      >
        <Form
          form={form}
          key={loginMode}
          layout="vertical"
          onFinish={(values) => void handleSubmit(values)}
          preserve={false}
        >
          {error && <Alert type="error" message={error} showIcon style={{ marginBottom: 12 }} />}
          {notice && <Alert type="success" message={notice} showIcon role="status" style={{ marginBottom: 12 }} />}

          <Form.Item
            label="邮箱"
            name="email"
            rules={[
              { required: true, type: 'email', transform: (v: string | undefined) => v?.trim(), message: '请填写有效的邮箱地址。' },
            ]}
          >
            <Input type="email" autoComplete="email" maxLength={254} placeholder="name@example.com" disabled={pending || googlePending} />
          </Form.Item>

          {registering && (
            <Form.Item label="昵称（可选）" name="displayName">
              <Input maxLength={50} placeholder="工作台显示名称" disabled={pending || googlePending} />
            </Form.Item>
          )}

          {!resetting && (
            <Form.Item
              label="密码"
              name="password"
              rules={[
                { required: true, message: '请输入密码。' },
                ...(registering ? [{ min: 6, max: 128, message: '密码至少需要 6 位字符。' }] : []),
              ]}
            >
              <Input.Password
                autoComplete={registering ? 'new-password' : 'current-password'}
                maxLength={128}
                placeholder={registering ? '至少 6 位字符' : '请输入登录密码'}
                disabled={pending || googlePending}
              />
            </Form.Item>
          )}

          {registering && (
            <Form.Item
              label="确认密码"
              name="confirmation"
              rules={[{ required: true, message: '请再次输入密码。' }]}
            >
              <Input.Password autoComplete="new-password" maxLength={128} placeholder="再次输入密码" disabled={pending || googlePending} />
            </Form.Item>
          )}

          <Form.Item style={{ marginBottom: 10 }}>
            <Button htmlType="submit" type="primary" block size="large" loading={pending} disabled={googlePending}>
              {resetting ? '发送密码重置邮件' : registering ? '注册并进入工作台' : '邮箱密码登录'}
            </Button>
          </Form.Item>

          <Space wrap style={{ width: '100%', justifyContent: 'space-between' }}>
            {loginMode !== 'account' && (
              <Button type="link" style={{ padding: 0 }} disabled={pending || googlePending} onClick={() => switchMode('account')}>
                已有账号？去登录
              </Button>
            )}
            {loginMode === 'account' && (
              <Button type="link" style={{ padding: 0 }} disabled={pending || googlePending} onClick={() => switchMode('register')}>
                没有账号？邮箱注册
              </Button>
            )}
            {loginMode === 'account' && (
              <Button type="link" style={{ padding: 0 }} disabled={pending || googlePending} onClick={() => switchMode('reset')}>
                忘记密码
              </Button>
            )}
          </Space>

          {!resetting && (
            <>
              <Divider plain style={{ margin: '14px 0' }}>或</Divider>
              <Button
                size="large"
                block
                loading={googlePending}
                disabled={pending}
                onClick={() => void handleGoogleSignIn()}
              >
                使用 Google 账号一键登录
              </Button>
              {showStandaloneLink && (
                <Alert
                  type="info"
                  showIcon
                  style={{ marginTop: 12 }}
                  message="如 Google 弹窗被拦截或处于内嵌预览窗口"
                  description={
                    <a href={standaloneUrl} target="_blank" rel="noopener noreferrer">
                      Open in Browser to Sign In（在新浏览器标签页打开并登录）
                    </a>
                  }
                />
              )}
            </>
          )}
        </Form>
      </Modal>
    </ConfigProvider>
  )
}
