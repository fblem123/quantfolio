import { useEffect, useState } from 'react'
import { setWorkspaceSession } from '../api/client'
import { FIREBASE_AUTH_ENABLED } from '../authMode'
import { readWorkspaceAccess, type WorkspaceUser } from './workspaceAccess'

export function useWorkspaceAccess() {
  const [access, setAccess] = useState<'loading' | 'guest' | 'member' | 'error'>('loading')
  const [tradeRetryScope, setTradeRetryScope] = useState('local')
  const [user, setUser] = useState<WorkspaceUser | undefined>(undefined)

  useEffect(() => {
    let activeController: AbortController | null = null
    let cancelled = false
    let unsubscribeFirebase: (() => void) | undefined

    const refresh = () => {
      activeController?.abort()
      const controller = new AbortController()
      activeController = controller
      void readWorkspaceAccess(controller.signal).then((result) => {
        if (controller.signal.aborted || cancelled) return
        if (result.status !== 'error') setWorkspaceSession(result.status === 'member' ? result.session : undefined)
        if (result.status === 'member') {
          setTradeRetryScope(result.tradeRetryScope ?? result.session ?? 'local')
          setUser(result.user)
        } else {
          setUser(undefined)
        }
        setAccess(result.status)
      })
    }

    if (FIREBASE_AUTH_ENABLED) {
      void Promise.all([import('firebase/auth'), import('../firebase')]).then(([{ onAuthStateChanged }, { auth }]) => {
        if (cancelled) return
        unsubscribeFirebase = onAuthStateChanged(auth, () => {
          refresh()
        })
      })
    } else {
      refresh()
    }

    return () => {
      cancelled = true
      unsubscribeFirebase?.()
      activeController?.abort()
    }
  }, [])

  return { access, tradeRetryScope, user }
}
