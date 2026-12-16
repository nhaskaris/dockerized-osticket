import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import './next/next.css'
import Next from './next/Next'

// follow the system light/dark setting (the real panel has its own switch, this page only previews the new backend)
const dark = window.matchMedia('(prefers-color-scheme: dark)')
const apply = () => { document.documentElement.dataset.theme = dark.matches ? 'dark' : 'light' }
apply()
dark.addEventListener('change', apply)

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Next />
  </StrictMode>,
)
