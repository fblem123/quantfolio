import { FIREBASE_AUTH_ENABLED } from '../authMode'

export type WorkspaceUser = {
  uid: string
  email?: string | null
  emailVerified?: boolean
  displayName?: string | null
  photoURL?: string | null
}

export type WorkspaceAccess =
  | { status: 'member'; session?: string; tradeRetryScope?: string; user?: WorkspaceUser }
  | { status: 'guest' | 'error' }

export async function readWorkspaceAccess(signal: AbortSignal): Promise<WorkspaceAccess> {
  try {
    if (FIREBASE_AUTH_ENABLED) {
      const { auth, ensureUserProfile } = await import('../firebase')
      await auth.authStateReady()
      const currentUser = auth.currentUser
      if (!currentUser) return { status: 'guest' }

      void ensureUserProfile(currentUser).catch(() => undefined)
      const idToken = await currentUser.getIdToken()
      const response = await fetch('/api/access', {
        signal,
        cache: 'no-store',
        headers: { Authorization: `Bearer ${idToken}` },
      })
      if (response.status === 401 || response.status === 403) return { status: 'guest' }
      if (response.ok) {
        const status = await response.json()
        if (status.authenticated === true) {
          return {
            status: 'member',
            session: status.workspace_session,
            tradeRetryScope: status.trade_retry_scope ?? currentUser.uid,
            user: {
              uid: currentUser.uid,
              email: currentUser.email,
              emailVerified: currentUser.emailVerified,
              displayName: currentUser.displayName,
              photoURL: currentUser.photoURL,
            },
          }
        }
      }
      return { status: 'error' }
    }

    const response = await fetch('/api/access', { signal, cache: 'no-store' })
    if (response.status === 401 || response.status === 403) return { status: 'guest' }
    if (response.ok) {
      const status = await response.json()
      if (status.authenticated === true) {
        return { status: 'member', session: status.workspace_session, tradeRetryScope: status.trade_retry_scope }
      }
    }
  } catch {
    return { status: 'error' }
  }
  return { status: 'error' }
}
