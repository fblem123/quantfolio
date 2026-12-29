import { initializeApp } from 'firebase/app'
import {
  GoogleAuthProvider,
  createUserWithEmailAndPassword,
  getAuth,
  sendEmailVerification,
  sendPasswordResetEmail,
  signInWithEmailAndPassword,
  signInWithPopup,
  signOut,
  updateProfile,
  type User,
} from 'firebase/auth'
import {
  doc,
  getDocFromServer,
  getFirestore,
  setDoc,
} from 'firebase/firestore'
import firebaseConfig from './firebase-applet-config.json'

const app = initializeApp(firebaseConfig)
export const db = getFirestore(app, firebaseConfig.firestoreDatabaseId)
export const auth = getAuth(app)

export enum OperationType {
  CREATE = 'create',
  UPDATE = 'update',
  DELETE = 'delete',
  LIST = 'list',
  GET = 'get',
  WRITE = 'write',
}

export interface FirestoreErrorInfo {
  error: string
  operationType: OperationType
  path: string | null
  authInfo: {
    userId?: string | null
    email?: string | null
    emailVerified?: boolean | null
    isAnonymous?: boolean | null
    tenantId?: string | null
    providerInfo?: { providerId?: string | null; email?: string | null }[]
  }
}

export function handleFirestoreError(
  error: unknown,
  operationType: OperationType,
  path: string | null,
): never {
  const u = auth.currentUser
  const errInfo: FirestoreErrorInfo = {
    error: error instanceof Error ? error.message : String(error),
    operationType,
    path,
    authInfo: {
      userId: u?.uid,
      email: u?.email,
      emailVerified: u?.emailVerified,
      isAnonymous: u?.isAnonymous,
      tenantId: u?.tenantId,
      providerInfo: u?.providerData?.map((p) => ({ providerId: p.providerId, email: p.email })) || [],
    },
  }
  console.error('Firestore Error: ', JSON.stringify(errInfo))
  throw new Error(JSON.stringify(errInfo))
}

export function getStandaloneSignInUrl(): string {
  const standaloneUrl = new URL(window.location.href)
  if (standaloneUrl.hostname === '127.0.0.1') {
    standaloneUrl.hostname = 'localhost'
  }
  return standaloneUrl.toString()
}

export function isEmbeddedWebview(): boolean {
  try {
    return window.self !== window.top
  } catch {
    return true
  }
}

function authErrorCode(err: unknown): string {
  return typeof err === 'object' && err !== null && 'code' in err ? String((err as { code?: unknown }).code) : ''
}

const POPUP_FALLBACK_CODES = new Set([
  'auth/popup-blocked',
  'auth/popup-closed-by-user',
  'auth/cancelled-popup-request',
  'auth/unauthorized-domain',
])

export async function signInWithGoogle(): Promise<{ user?: User; error?: string; showStandaloneLink?: boolean }> {
  const standaloneUrl = new URL(window.location.href)
  if (standaloneUrl.hostname === '127.0.0.1') {
    standaloneUrl.hostname = 'localhost'
    window.location.replace(standaloneUrl.toString())
    return {}
  }
  try {
    const provider = new GoogleAuthProvider()
    const credential = await signInWithPopup(auth, provider)
    return { user: credential.user }
  } catch (err: unknown) {
    const code = authErrorCode(err)
    const showStandaloneLink = isEmbeddedWebview() || POPUP_FALLBACK_CODES.has(code)
    if (code === 'auth/unauthorized-domain') {
      return { error: '当前域名授权正在生效中，请稍候 1 分钟后刷新重试，或在新浏览器窗口中打开登录。', showStandaloneLink: true }
    }
    if (code === 'auth/popup-blocked' || code === 'auth/popup-closed-by-user' || code === 'auth/cancelled-popup-request') {
      return { error: '登录弹窗被拦截或已关闭，请允许弹窗或点击下方链接在新窗口登录。', showStandaloneLink: true }
    }
    return { error: 'Google 登录暂时失败，请稍后重试。', showStandaloneLink }
  }
}

export async function signInWithEmail(email: string, password: string): Promise<{ user?: User; error?: string }> {
  try {
    const credential = await signInWithEmailAndPassword(auth, email.trim(), password)
    return { user: credential.user }
  } catch (err: unknown) {
    const code = authErrorCode(err)
    if (code === 'auth/invalid-credential' || code === 'auth/wrong-password' || code === 'auth/user-not-found') {
      return { error: '邮箱或密码错误，请检查后重试。' }
    }
    if (code === 'auth/invalid-email') return { error: '请填写有效的邮箱地址。' }
    if (code === 'auth/too-many-requests') return { error: '尝试次数过多，请稍后再试或使用「忘记密码」。' }
    if (code === 'auth/user-disabled') return { error: '该账号已被停用，请联系管理员。' }
    if (code === 'auth/operation-not-allowed') return { error: '邮箱/密码登录尚未启用，请改用 Google 账号登录。' }
    if (code === 'auth/network-request-failed') return { error: '网络连接失败，请稍后重试。' }
    return { error: '登录暂时失败，请稍后重试。' }
  }
}

export async function registerWithEmail(
  email: string,
  password: string,
  displayName?: string,
): Promise<{ user?: User; error?: string; verificationSent?: boolean }> {
  try {
    const credential = await createUserWithEmailAndPassword(auth, email.trim(), password)
    const cleanName = displayName?.trim().slice(0, 100)
    if (cleanName) {
      await updateProfile(credential.user, { displayName: cleanName }).catch(() => undefined)
    }
    let verificationSent = false
    try {
      await sendEmailVerification(credential.user)
      verificationSent = true
    } catch {
      verificationSent = false
    }
    return { user: credential.user, verificationSent }
  } catch (err: unknown) {
    const code = authErrorCode(err)
    if (code === 'auth/email-already-in-use') return { error: '该邮箱已注册，请直接登录或使用「忘记密码」。' }
    if (code === 'auth/weak-password') return { error: '密码至少需要 6 位字符（建议 8 位以上包含字母和数字）。' }
    if (code === 'auth/invalid-email') return { error: '请填写有效的邮箱地址。' }
    if (code === 'auth/too-many-requests') return { error: '请求过于频繁，请稍后重试。' }
    if (code === 'auth/operation-not-allowed') return { error: '邮箱注册尚未启用，请改用 Google 账号登录。' }
    if (code === 'auth/network-request-failed') return { error: '网络连接失败，请稍后重试。' }
    return { error: '注册暂时失败，请稍后重试。' }
  }
}

export async function resetPasswordByEmail(email: string): Promise<{ ok: boolean; message: string }> {
  try {
    await sendPasswordResetEmail(auth, email.trim())
    return { ok: true, message: '如果该邮箱已注册，密码重置邮件已发送，请查收收件箱或垃圾邮件箱。' }
  } catch (err: unknown) {
    const code = authErrorCode(err)
    if (code === 'auth/user-not-found') {
      return { ok: true, message: '如果该邮箱已注册，密码重置邮件已发送，请查收收件箱或垃圾邮件箱。' }
    }
    if (code === 'auth/invalid-email') return { ok: false, message: '请填写有效的邮箱地址。' }
    if (code === 'auth/too-many-requests') return { ok: false, message: '发送过于频繁，请稍后再试。' }
    if (code === 'auth/operation-not-allowed') return { ok: false, message: '邮箱密码重置暂未启用。' }
    return { ok: false, message: '重置邮件发送失败，请稍后重试。' }
  }
}

export async function resendVerificationEmail(): Promise<{ ok: boolean; message: string }> {
  const user = auth.currentUser
  if (!user) return { ok: false, message: '请先登录。' }
  try {
    await sendEmailVerification(user)
    return { ok: true, message: '验证邮件已重新发送，请查收邮箱并点击验证链接。' }
  } catch (err: unknown) {
    const code = authErrorCode(err)
    if (code === 'auth/too-many-requests') return { ok: false, message: '发送过于频繁，请稍后再试。' }
    return { ok: false, message: '验证邮件发送失败，请稍后重试。' }
  }
}

export async function refreshCurrentUserToken(): Promise<boolean> {
  const user = auth.currentUser
  if (!user) return false
  await user.reload()
  await user.getIdToken(true)
  return user.emailVerified
}

export async function signOutGoogle(): Promise<void> {
  await signOut(auth)
}

export async function getFirebaseIdToken(): Promise<string | undefined> {
  const user = auth.currentUser
  if (!user) return undefined
  return user.getIdToken()
}

export async function ensureUserProfile(user: User): Promise<void> {
  const path = `users/${user.uid}`
  const ref = doc(db, 'users', user.uid)
  const nowIso = new Date().toISOString()

  let exists = false
  try {
    const snap = await getDocFromServer(ref)
    exists = snap.exists()
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err)
    if (msg.includes('the client is offline')) {
      console.warn('Firestore client is offline; check Firebase config and network connectivity.')
      return
    }
    if (msg.includes('Missing or insufficient permissions')) {
      handleFirestoreError(err, OperationType.GET, path)
    }
    return
  }

  const profile: Record<string, unknown> = {
    uid: user.uid,
    updatedAt: nowIso,
  }
  if (!exists) {
    profile.createdAt = nowIso
    profile.holdingCount = 0
    profile.transactionCount = 0
    profile.watchlistCount = 0
  }
  if (user.displayName) profile.displayName = user.displayName.slice(0, 100)
  if (user.photoURL && /^https?:\/\//.test(user.photoURL)) profile.photoURL = user.photoURL.slice(0, 2048)
  if (user.email) profile.email = user.email.slice(0, 320)

  try {
    await setDoc(ref, profile, { merge: true })
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err)
    if (msg.includes('Missing or insufficient permissions')) {
      handleFirestoreError(err, exists ? OperationType.UPDATE : OperationType.CREATE, path)
    }
    console.warn('Could not sync user profile document:', msg)
  }
}
