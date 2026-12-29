/**
 * Build-time authentication mode toggle:
 * - Default (false): self-hosted cookie / email-code workspace login (agentzc.online & Docker Compose).
 * - VITE_FIREBASE_AUTH=true: Firebase Auth (Email/Password + Google Sign-In) for Google Cloud Run.
 */
export const FIREBASE_AUTH_ENABLED = import.meta.env.VITE_FIREBASE_AUTH === 'true'
