import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App'
import { loadStrings, onSignIn } from './i18n'
import SignIn from './SignIn'
import Gate from './TwoFactorSetup'

loadStrings().then(() =>
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      {onSignIn() ? <SignIn /> : <Gate><App /></Gate>}
    </StrictMode>,
  ),
)
