import { StrictMode, useSyncExternalStore } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { lazy, Suspense } from 'react'
import { isSiteTabHash } from './core/sites/siteTabAddress'
import { initializePolicy, policyStatus, watchPolicy } from './core/security/panelPolicy'

const SiteTabView = lazy(() => import('./screens/SiteTabView'))
initializePolicy()
export function Client() {
  const status = useSyncExternalStore(watchPolicy,policyStatus)
  if (status === "loading") return <p role="status" className="p-6">Проверяем профиль…</p>
  if (status === "error") return <main className="p-6" role="alert">
    <h1 className="text-lg font-semibold">Профиль закрыт</h1>
    <p>Приложение не подтвердило настройки безопасности. Проверьте доступ к хранилищу и откройте панель заново.</p>
    <button className="mt-4 rounded-lg border px-3 py-2" onClick={()=>window.location.reload()}>Повторить проверку</button>
  </main>
  const pending = status === "changing" || status === "locking" || status === "password" || status === "editing" || status === "opening"
  return <>
    <div className="h-full" inert={pending} hidden={status === "locking"}><App /></div>
    {pending && <div role="status" className="fixed inset-0 z-[9999] grid place-items-center bg-black/95 text-white">{status === "opening" ? "Открываем учётную запись…" : status === "password" ? "Смена пароля в окне AltNet…" : status === "editing" ? "Проверяем изменения в окне AltNet…" : "Закрываем соединения…"}</div>}
  </>
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {isSiteTabHash(window.location.hash) ? <Suspense fallback={<p role="status">Открываем страницу…</p>}><SiteTabView /></Suspense> : <Client />}
  </StrictMode>,
)
