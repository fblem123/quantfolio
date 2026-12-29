import { lazy, Suspense } from 'react'
import { FIREBASE_AUTH_ENABLED } from '../authMode'
import SelfHostedWorkspaceLogin from './SelfHostedWorkspaceLogin'

export type LoginMode = 'account' | 'register' | 'reset' | 'legacy'

const FirebaseWorkspaceLogin = lazy(() => import('./FirebaseWorkspaceLogin'))

export default function WorkspaceLogin(props: {
  initialMode: LoginMode
  onClose: () => void
  onSuccess: () => void
}) {
  if (FIREBASE_AUTH_ENABLED) {
    return (
      <Suspense fallback={null}>
        <FirebaseWorkspaceLogin {...props} />
      </Suspense>
    )
  }
  return <SelfHostedWorkspaceLogin {...props} />
}
