import { useEffect, useLayoutEffect, useReducer, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import {
  ArrowDownLeft, ArrowLeft, ArrowRight, ArrowUpRight, AudioLines,
  BookOpen, Compass, CornerDownLeft, Globe2, History, Layers2,
  Maximize2, Minimize2, Plus, Radio, SquareStack, X,
} from 'lucide-react'
import { createBrowserTab, parseBrowserAddress } from '../core/sites/browserNavigation'
import type { BrowserTab } from '../core/sites/browserNavigation'
import ReadingInbox from './ReadingInbox'
import './browser.css'
import { MotifArtwork, RoomMark } from './MotifArt'
import type { BrandMotif } from './brandMotifs'
import { journalPages, foldAt, foldCaption, foldKeyPrefix, readFolds, unfoldAt, writeFold, type ReadingFold } from './readingFolds'

const HOME = 'alt://home'
const [ATLAS, FIELD, ABOUT]: readonly string[] = journalPages
type Variant = 'signal' | 'folio'

function titleFor(url: string) {
  if (url === HOME) return 'Новая вкладка'
  if (url === ATLAS) return 'Атлас эфира'
  if (url === FIELD) return 'Короткие волны'
  if (url === ABOUT) return 'О журнале'
  return 'Адрес вне показа'
}

function normalize(input: string) {
  const value = input.trim().replace(/^(?:alt:\/\/(?:atlas\.alt|site\/atlas)|atlas\.alt)(?=\/|$)/i, ATLAS).replace(/\/$/, '')
  if ([ATLAS, FIELD, ABOUT].includes(value)) return value
  return parseBrowserAddress(input).url
}

type Session = { tabs: BrowserTab[]; active: string; request: number }
const RESUME_KEY = 'altnet.designReview.browser.v1'
const LOCAL_PAGES = [HOME, ATLAS, FIELD, ABOUT]
const MAX_SAVED_TABS = 8
const MAX_HISTORY = 16
const MAX_SCROLL = 100000
type ReadingState = { session: Session; positions: Map<string, number>; recent?: string }

function isIndex(value: unknown, limit: number): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 && value < limit
}

function readReadingState(resume: boolean, sequence: number): ReadingState {
  const initial = () => ({ session: initialSession(sequence), positions: new Map<string, number>() })
  if (!resume || sequence > 0) return initial()
  try {
    const raw = localStorage.getItem(RESUME_KEY)
    if (!raw || raw.length > 8192) return initial()
    const data = JSON.parse(raw)
    if (!Array.isArray(data?.tabs) || !data.tabs.length || data.tabs.length > MAX_SAVED_TABS || !isIndex(data.active, data.tabs.length)) return initial()
    const tabs: BrowserTab[] = []
    const positions = new Map<string, number>()
    for (const item of data.tabs) {
      if (!Array.isArray(item?.pages) || item.pages.length > MAX_HISTORY ||
        !isIndex(item.cursor, item.pages.length) || !item.pages.every((n: unknown) => isIndex(n, LOCAL_PAGES.length)) ||
        !Array.isArray(item.scroll) || item.scroll.length !== LOCAL_PAGES.length ||
        !item.scroll.every((n: unknown) => isIndex(n, MAX_SCROLL + 1))) return initial()
      const tab = createBrowserTab()
      const history = item.pages.map((n: number) => LOCAL_PAGES[n]) as string[]
      const url = history[item.cursor]
      tabs.push({ ...tab, history, url, title: titleFor(url), cursor: item.cursor })
      LOCAL_PAGES.forEach((page, index) => positions.set(tab.id + ':' + page, item.scroll[index]))
    }
    const recent = isIndex(data.recent, LOCAL_PAGES.length) && data.recent > 0 ? LOCAL_PAGES[data.recent] : undefined
    return { session: { tabs, active: tabs[data.active].id, request: sequence }, positions, recent }
  } catch {
    return initial()
  }
}

function saveReadingState(session: Session, positions: Map<string, number>, recent: string | undefined, previous?: string) {
  const active = session.tabs.findIndex(t => t.id === session.active)
  const start = Math.max(0, active - MAX_SAVED_TABS + 1)
  const tabs = session.tabs.slice(start, start + MAX_SAVED_TABS).map(tab => {
    const first = Math.max(0, Math.min(tab.cursor - Math.floor(MAX_HISTORY / 2), tab.history.length - MAX_HISTORY))
    return {
      pages: tab.history.slice(first, first + MAX_HISTORY).map(url => Math.max(0, LOCAL_PAGES.indexOf(url))),
      cursor: tab.cursor - first,
      scroll: LOCAL_PAGES.map(url => Math.min(MAX_SCROLL, Math.max(0, Math.round(positions.get(tab.id + ':' + url) ?? 0)))),
    }
  })
  const snapshot = JSON.stringify({ active: active - start, tabs, recent: LOCAL_PAGES.indexOf(recent ?? '') })
  if (snapshot === previous) return previous
  try {
    localStorage.setItem(RESUME_KEY, snapshot)
    return snapshot
  } catch { return previous }
}
type Action =
  | { kind: 'address'; url: string }
  | { kind: 'move'; offset: number }
  | { kind: 'focus'; id: string }
  | { kind: 'close'; id: string }
  | { kind: 'open'; tab: BrowserTab }
  | { kind: 'request'; sequence: number; spare: BrowserTab }

function withAddress(tab: BrowserTab, url: string) {
  if (tab.url === url) return tab
  return { ...tab, url, title: titleFor(url), history: [...tab.history.slice(0, tab.cursor + 1), url], cursor: tab.cursor + 1 }
}

function initialSession(sequence: number): Session {
  const first = createBrowserTab()
  return { tabs: [sequence > 0 ? withAddress(first, ATLAS) : first], active: first.id, request: sequence }
}

function update(state: Session, action: Action): Session {
  const current = state.tabs.find(tab => tab.id === state.active)!
  if (action.kind === 'request') {
    const existing = state.tabs.find(tab => tab.url === ATLAS)
    if (existing) return { ...state, request: action.sequence, active: existing.id }
    const reuse = current.url === HOME
    const next = withAddress(reuse ? current : action.spare, ATLAS)
    return {
      request: action.sequence, active: next.id,
      tabs: reuse ? state.tabs.map(tab => tab.id === next.id ? next : tab) : [...state.tabs, next],
    }
  }
  if (action.kind === 'open') return { ...state, tabs: [...state.tabs, action.tab], active: action.tab.id }
  if (action.kind === 'focus') return state.tabs.some(tab => tab.id === action.id) ? { ...state, active: action.id } : state
  if (action.kind === 'close') {
    const index = state.tabs.findIndex(tab => tab.id === action.id)
    if (index < 0) return state
    if (state.tabs.length === 1) {
      const reset = { ...current, url: HOME, title: titleFor(HOME), history: [HOME], cursor: 0 }
      return { ...state, tabs: [reset] }
    }
    const tabs = state.tabs.filter(tab => tab.id !== action.id)
    return { ...state, tabs, active: state.active === action.id ? tabs[Math.min(index, tabs.length - 1)].id : state.active }
  }
  let next: BrowserTab
  if (action.kind === 'address') next = withAddress(current, action.url)
  else {
    const cursor = current.cursor + action.offset
    if (cursor < 0 || cursor >= current.history.length) return state
    const url = current.history[cursor]
    next = { ...current, cursor, url, title: titleFor(url) }
  }
  return { ...state, tabs: state.tabs.map(tab => tab.id === next.id ? next : tab) }
}

function Tool({ label, children, onClick, disabled, className = '' }: {
  label: string; children: ReactNode; onClick: () => void; disabled?: boolean; className?: string
}) {
  return <button type="button" className={'db-tool ' + className} onClick={onClick} aria-label={label} title={label} disabled={disabled}>{children}</button>
}

function AddressBar({ url, go }: { url: string; go: (url: string) => void }) {
  const [value, setValue] = useState(url === HOME ? '' : url)
  const [message, setMessage] = useState('')
  const field = useRef<HTMLInputElement>(null)
  function submit(event: FormEvent) {
    event.preventDefault()
    try {
      const address = normalize(value)
      go(address)
      setValue(address === HOME ? '' : address)
      setMessage('')
      field.current?.blur()
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Проверьте адрес.')
    }
  }
  return <form className="db-address" onSubmit={submit} aria-label="Переход по адресу">
    <Globe2 size={16} aria-hidden="true" />
    <input ref={field} aria-label="Адрес сайта" placeholder="Введите адрес Alt или IPFS" value={value}
      maxLength={2048} inputMode="url" enterKeyHint="go" autoCapitalize="none" autoCorrect="off" autoComplete="off" spellCheck={false}
      aria-invalid={!!message} onFocus={event => event.target.select()}
      onChange={event => { setValue(event.target.value); setMessage('') }}
      onKeyDown={event => { if (event.key === 'Escape') { setValue(url === HOME ? '' : url); setMessage(''); field.current?.blur() } }} />
    <button type="submit" title="Перейти по адресу" aria-label="Перейти по адресу"><CornerDownLeft size={15} /></button>
    {message && <p role="alert" className="db-error">{message}</p>}
  </form>
}

/** Авторская иллюстрация выпуска. Генерируется локально один раз на размер и тему. */
function WaveChart() {
  const canvas = useRef<HTMLCanvasElement>(null)
  useEffect(() => {
    const el = canvas.current
    if (!el) return
    function paint() {
      if (!el) return
      const { width: w, height: h } = el.getBoundingClientRect()
      if (w < 1 || h < 1) return
      const pixel = Math.min(window.devicePixelRatio || 1, 2)
      el.width = Math.round(w * pixel); el.height = Math.round(h * pixel)
      const ctx = el.getContext('2d')
      if (!ctx) return
      ctx.scale(pixel, pixel)
      const base = '#ebbd88'
      ctx.fillStyle = base; ctx.fillRect(0, 0, w, h)
      ctx.lineWidth = 0.65; ctx.strokeStyle = '#b9976c'
      for (let y = h * .13; y < h; y += h * .13) {
        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke()
      }
      for (let x = w * .11; x < w; x += w * .11) {
        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke()
      }
      const rows = 48
      for (let i = 0; i < rows; i++) {
        const d = i / (rows - 1)
        const baseline = h * (.32 + d * .54)
        const curve = new Path2D()
        for (let k = 0; k <= 185; k++) {
          const u = k / 185
          const a = u - .39 - .13 * Math.sin(5 * d + .4)
          const b = u - .62 + .07 * Math.cos(5.5 * d)
          const waves = Math.exp(-a * a * 75) * (.24 + .075 * Math.cos(d * 8)) +
            Math.exp(-b * b * 130) * (.09 + .11 * Math.sin(d * 4)) +
            Math.sin(u * 36 - d * 7) * .019 * Math.sin(u * Math.PI) ** 2
          const y = baseline - h * waves * Math.sin(Math.PI * (.16 + d * .8))
          if (k === 0) curve.moveTo(0, y)
          else curve.lineTo(u * w, y)
        }
        const below = new Path2D(curve)
        below.lineTo(w, h); below.lineTo(0, h); below.closePath()
        ctx.fillStyle = base; ctx.fill(below)
        ctx.strokeStyle = `hsl(${160 - d * 5} 26% ${23 + 7 * d}%)`
        ctx.lineWidth = 1.05; ctx.stroke(curve)
      }
      ctx.strokeStyle = '#435646'; ctx.lineWidth = 1
      for (const x of [.045, .955]) for (const y of [.08, .92]) {
        const cx = x * w, cy = y * h
        ctx.beginPath(); ctx.moveTo(cx - 4, cy); ctx.lineTo(cx + 4, cy); ctx.moveTo(cx, cy - 4); ctx.lineTo(cx, cy + 4); ctx.stroke()
      }
    }
    paint()
    const observer = new ResizeObserver(paint)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])
  return <figure className="db-chart" data-reading-point="chart">
    <canvas ref={canvas} role="img" aria-label="Иллюстрация к выпуску. Тонкие линии радиоволн складываются в горный хребет." />
    <span className="db-chart-tag">SW / 01</span><span className="db-chart-caption">ПОЛОСА КОРОТКИХ ВОЛН</span>
  </figure>
}

function Atlas({ url, go }: {url: string; go: (url: string) => void}) {
  return <article className="db-atlas">
    <header className="db-mast">
      <button className="db-publication" onClick={() => go(ATLAS)}><AudioLines aria-hidden="true" /><span>Атлас эфира</span></button>
      <nav aria-label="Страницы журнала"><button onClick={() => go(FIELD)} aria-current={url === FIELD ? 'page' : undefined}>Выпуск</button>
        <button onClick={() => go(ABOUT)} aria-current={url === ABOUT ? 'page' : undefined}>О журнале</button></nav>
    </header>
    {url === ATLAS ? <>
      <div className="db-issue">
        <div className="db-issue-copy">
          <p className="db-kicker"><span /> Выпуск 01 <i /> Берег</p>
          <h1 data-reading-point="cover">Тишина на <em>коротких</em> волнах</h1>
          <p className="db-summary" data-reading-point="summary">Ночная смена на мысе, карманный приёмник и голоса, которые можно услышать между станциями.</p>
          <button className="db-read" onClick={() => go(FIELD)}>Читать выпуск <ArrowUpRight size={18} /></button>
        </div>
        <WaveChart />
      </div>
      <footer className="db-site-foot"><span><Radio size={15} /> Независимый журнал</span><span>Иллюстрация редакции</span></footer>
    </> : url === FIELD ? <div className="db-reading">
      <p className="db-kicker"><span /> Полевая запись <i /> Выпуск 01</p>
      <h1 data-reading-point="field">Между станциями</h1>
      <p className="db-lede" data-reading-point="intro">У полуночи нет собственной частоты. Нужно медленно повернуть колесо приёмника, чтобы услышать, как она наступает.</p>
      <WaveChart />
      <h2 data-reading-point="cape">Мыс, 00:18</h2>
      <p>Ветер тянул вдоль берега прибой и обрывки речи. На склоне хватало одного деления шкалы, чтобы шум мотора сменился далёким разговором. Мы отмечали в блокноте время, направление ветра и паузы.</p>
      <button className="db-text-link" onClick={() => go(ABOUT)}>Кто делает журнал <ArrowRight size={16} /></button>
    </div> : <div className="db-reading db-about">
      <p className="db-kicker"><span /> Редакция</p><h1>О журнале</h1>
      <p className="db-lede" data-reading-point="editors">«Атлас эфира» собирает короткие полевые записи о звуках вокруг нас.</p>
      <p>Эту историю и иллюстрацию мы подготовили для просмотра дизайна AltNet. Их можно открыть из переписки и прочитать целиком в одной вкладке.</p>
      <button className="db-read" onClick={() => go(FIELD)}>К выпуску <ArrowRight size={16} /></button>
    </div>}
  </article>
}

function NewTabPage({ go, focusAddress, recent, motif, roomId, folds, openFold, removeFold }: {
  go: (url: string) => void; focusAddress: () => void; recent: string | undefined; motif: BrandMotif; roomId: string
  folds: ReadingFold[]; openFold: (fold: ReadingFold) => void; removeFold: (page: number) => void
}) {
  return <div className="db-new-page">
    <div className="db-new-wrap">
      <div className="db-new-hero">
        <div className="db-new-copy">
          <div className="db-new-brand"><img src="/altnet-logo.png" width="30" height="30" alt="" /><b>AltNet</b><span>Браузер</span></div>
          <h1>Новая<br/>вкладка<span>.</span></h1>
          <button className="db-focus-address" onClick={focusAddress}>Ввести адрес <CornerDownLeft size={16}/></button>
        </div>
        <div className="db-orbits bm-browser-art" data-cover={motif} aria-hidden="true">
          <MotifArtwork motif={motif} roomId={roomId}/>
        </div>
      </div>
      {folds.length > 0 && <section className="db-folds" aria-label="Загнутые уголки">
        <h2>Загнутые уголки</h2>
        <ul>{folds.map(fold => <li key={fold.page}>
          <button type="button" className="db-reopen-fold" onClick={() => openFold(fold)}>
            <span className="db-paper-corner" aria-hidden="true"/><span><strong>{titleFor(journalPages[fold.page])}</strong><small>{foldCaption(fold)}</small></span>
          </button>
          <button type="button" className="db-tool" aria-label={'Убрать уголок — ' + titleFor(journalPages[fold.page])} onClick={() => removeFold(fold.page)}><X size={17}/></button>
        </li>)}</ul>
      </section>}
      <section className="db-new-library" aria-label="Библиотека браузера">
        <h2>{recent ? 'Продолжить чтение' : 'Библиотека'}</h2>
        <div className="db-new-links">
          <button className="db-saved" onClick={() => go(recent ?? ATLAS)}>
            <span className="db-saved-icon">{recent ? <History size={19}/> : <AudioLines size={20}/>}</span>
            <span><strong>{recent ? titleFor(recent) : 'Атлас эфира'}</strong><small>{recent ? 'Открывали в этом сеансе' : 'Журнал полевых записей'}</small></span><ArrowUpRight size={17}/>
          </button>
          <button className="db-saved" onClick={() => go(recent === FIELD ? ATLAS : FIELD)}>
            <span className="db-saved-icon db-saved-paper"><BookOpen size={19}/></span>
            <span><strong>{recent === FIELD ? 'Атлас эфира' : 'Короткие волны'}</strong><small>{recent === FIELD ? 'На обложку журнала' : 'Выпуск 01 · Берег'}</small></span><ArrowUpRight size={17}/>
          </button>
        </div>
      </section>
    </div>
  </div>
}

export default function DesignBrowser({ onReturn, variant, siteRequest, returnLabel, returnRoomId, motif, homeMotif, resume = false, visible = false, onDemoReply, onDemoIncoming }: {
  onReturn: () => void; variant: Variant; siteRequest: number; returnLabel?: string
  returnRoomId: string; motif: BrandMotif; homeMotif: BrandMotif
  resume?: boolean; visible?: boolean; onDemoReply?: (text: string) => void; onDemoIncoming?: () => void
}) {
  const [initial] = useState(() => readReadingState(resume, siteRequest))
  const [session, dispatch] = useReducer(update, initial.session)
  const root = useRef<HTMLElement>(null)
  const dialog = useRef<HTMLDialogElement>(null)
  const currentView = useRef<HTMLDivElement>(null)
  const [folds, setFolds] = useState(readFolds)
  const pendingFold = useRef<ReadingFold | null>(null)
  useEffect(() => {
    function sync(event: StorageEvent) {
      if (event.key === null || event.key.startsWith(foldKeyPrefix)) setFolds(readFolds())
    }
    window.addEventListener('storage', sync)
    return () => window.removeEventListener('storage', sync)
  }, [])
  const positions = useRef(initial.positions)
  const lastSaved = useRef<string>(undefined)
  const [lastRead, setLastRead] = useState(initial.recent)
  const mobileTabs = useRef<HTMLButtonElement>(null)
  const [full, setFull] = useState(Boolean(document.fullscreenElement))
  const [fullError, setFullError] = useState('')
  useEffect(() => {
    const sync = () => setFull(Boolean(document.fullscreenElement))
    document.addEventListener('fullscreenchange', sync)
    return () => document.removeEventListener('fullscreenchange', sync)
  }, [])
  async function toggleFullscreen() {
    dialog.current?.close()
    try {
      if (document.fullscreenElement) await document.exitFullscreen()
      else await document.documentElement.requestFullscreen()
      setFullError('')
    } catch {
      setFullError('Эта версия браузера ограничивает переход в полный экран. На компьютере можно нажать F11.')
    }
  }
  const fullLabel = full ? 'Выйти из полного экрана' : 'На весь экран'
  const FullIcon = full ? Minimize2 : Maximize2
  useEffect(() => {
    if (siteRequest > session.request) dispatch({ kind: 'request', sequence: siteRequest, spare: createBrowserTab() })
  }, [siteRequest, session.request])
  const tab = session.tabs.find(item => item.id === session.active)!
  const journalPage = journalPages.findIndex(url => url === tab.url)
  const hasFold = folds.some(fold => fold.page === journalPage)
  const locationKey = tab.id + ':' + tab.url
  useEffect(() => {
    if ([ATLAS, FIELD, ABOUT].includes(tab.url)) setLastRead(tab.url)
  }, [tab.url])
  useLayoutEffect(() => {
    if (!visible) return
    const pane = currentView.current
    const fold = pendingFold.current
    if (pane) {
      pane.scrollTop = fold && fold.page === journalPage ? unfoldAt(fold, pane) : positions.current.get(locationKey) || 0
      pendingFold.current = null
    }
    root.current?.querySelector('[aria-current="page"].db-tab-focus')?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [journalPage, locationKey, visible])
  useEffect(() => {
    const pane = currentView.current
    if (!visible || !pane) return
    let pending: number | undefined
    const flush = () => {
      window.clearTimeout(pending)
      pending = undefined
      lastSaved.current = saveReadingState(session, positions.current, lastRead, lastSaved.current)
    }
    const scroll = () => {
      if (!pane.getClientRects().length) return
      positions.current.set(locationKey, pane.scrollTop)
      window.clearTimeout(pending)
      pending = window.setTimeout(flush, 180)
    }
    const departure = () => {
      if (pane.getClientRects().length) positions.current.set(locationKey, pane.scrollTop)
      flush()
    }
    const background = () => { if (document.hidden) departure() }
    flush()
    pane.addEventListener('scroll', scroll, { passive: true })
    window.addEventListener('pagehide', departure)
    document.addEventListener('visibilitychange', background)
    return () => {
      pane.removeEventListener('scroll', scroll)
      window.removeEventListener('pagehide', departure)
      document.removeEventListener('visibilitychange', background)
      if (pending !== undefined) flush()
    }
  }, [locationKey, session, lastRead, visible])
  useEffect(() => {
    function keys(event: KeyboardEvent) {
      if (!root.current?.getClientRects().length || dialog.current?.open) return
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'l') {
        event.preventDefault(); root.current.querySelector('input')?.focus()
      } else if (event.altKey && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
        event.preventDefault(); dispatch({ kind: 'move', offset: event.key === 'ArrowLeft' ? -1 : 1 })
      }
    }
    window.addEventListener('keydown', keys)
    return () => window.removeEventListener('keydown', keys)
  }, [])
  function focusTab(id: string) { dispatch({ kind: 'focus', id }); dialog.current?.close() }
  function newTab() { dispatch({ kind: 'open', tab: createBrowserTab() }); dialog.current?.close() }
  const go = (url: string) => dispatch({ kind: 'address', url })
  function changeFold(page: number, add?: ReadingFold) {
    const next = folds.filter(fold => fold.page !== page)
    if (add) next.unshift(add)
    setFolds(next)
    writeFold(page, add)
  }
  function toggleFold() {
    if (currentView.current && journalPage >= 0) {
      changeFold(journalPage, hasFold ? undefined : foldAt(journalPage, currentView.current))
    }
  }
  function openFold(fold: ReadingFold) {
    pendingFold.current = fold
    go(journalPages[fold.page])
  }
  const move = (offset: number) => dispatch({ kind: 'move', offset })
  const close = (id: string) => {
    for (const key of positions.current.keys()) if (key.startsWith(id + ':')) positions.current.delete(key)
    dispatch({ kind: 'close', id })
  }
  return <section className={'db-browser db-' + variant} ref={root} aria-label="Браузер AltNet">
    <div className="db-tabs-line">
      <button type="button" className="db-origin" onClick={onReturn} aria-label="К общению" aria-description={returnLabel} title={returnLabel ? 'Вернуться — ' + returnLabel : 'Вернуться в общение'}><RoomMark motif={motif} roomId={returnRoomId}/><span>{returnLabel || 'К общению'}</span><ArrowDownLeft size={14} /></button>
      <div className="db-tab-list" aria-label="Открытые вкладки">{session.tabs.map((item, index) => <div className={'db-tab' + (item.id === tab.id ? ' db-active' : '')} key={item.id}>
        <button className="db-tab-focus" onClick={() => focusTab(item.id)} aria-label={`Вкладка ${index + 1} — ${titleFor(item.url)}`} aria-current={item.id === tab.id ? 'page' : undefined}>{item.url.startsWith(ATLAS) ? <AudioLines size={15} /> : <Compass size={15} />}<span>{titleFor(item.url)}</span></button>
        <button className="db-tab-close" onClick={() => close(item.id)} aria-label={'Закрыть вкладку «' + titleFor(item.url) + '»'}><X size={13} /></button>
      </div>)}</div>
      <Tool label="Новая вкладка" onClick={newTab}><Plus size={18} /></Tool>
    </div>
    <div className="db-toolbar">
      <div className="db-history">
        <Tool label="Назад" disabled={tab.cursor === 0} onClick={() => move(-1)}><ArrowLeft size={18} /></Tool>
        <Tool label="Вперёд" disabled={tab.cursor === tab.history.length - 1} onClick={() => move(1)}><ArrowRight size={18} /></Tool>
      </div>
      <AddressBar key={locationKey} url={tab.url} go={go} />
      {journalPage >= 0 && <button className="db-tool db-fold-action" type="button" aria-label="Загнуть уголок"
        aria-pressed={hasFold} title={hasFold ? 'Убрать загнутый уголок' : 'Загнуть уголок в этом месте'} onClick={toggleFold}>
        <span className="db-paper-corner" aria-hidden="true"/>
      </button>}
      <ReadingInbox onDemoReply={onDemoReply} onDemoIncoming={onDemoIncoming} />
      <span className="db-local-label">Просмотр дизайна</span>
      <Tool className="db-expand" label={fullLabel} onClick={() => void toggleFullscreen()}><FullIcon size={16} /></Tool>
    </div>
    {fullError && <div className="db-full-error" role="status">{fullError}<Tool label="Скрыть подсказку" onClick={() => setFullError('')}><X size={16}/></Tool></div>}
    <div ref={currentView} className="db-viewport">
      {tab.url === HOME ? <NewTabPage go={go} motif={homeMotif} roomId={returnRoomId} recent={lastRead} folds={folds} openFold={openFold} removeFold={changeFold}
        focusAddress={() => root.current?.querySelector('input')?.focus()} />
        : [ATLAS, FIELD, ABOUT].includes(tab.url) ? <Atlas url={tab.url} go={go} /> : <div className="db-start">
        <div className="db-start-mark"><BookOpen /></div><h1>Адрес вне показа</h1>
        <p>В этом просмотре доступны страницы «Атласа эфира». Другие адреса можно открыть в установленном браузере AltNet.</p>
        <button className="db-read" onClick={() => go(ATLAS)}>Открыть журнал <ArrowRight size={16} /></button>
      </div>}
    </div>
    <div className="db-mobile-bar">
      <button type="button" className="db-tool db-mobile-return" aria-label="Вернуться в общение" aria-description={returnLabel} title={returnLabel ? 'Вернуться — ' + returnLabel : 'Вернуться в общение'} onClick={onReturn}><RoomMark motif={motif} roomId={returnRoomId}/><small>{returnLabel || 'Общение'}</small></button>
      <Tool label="Назад" onClick={() => move(-1)} disabled={tab.cursor === 0}><ArrowLeft /></Tool>
      <Tool label="Вперёд" onClick={() => move(1)} disabled={tab.cursor === tab.history.length - 1}><ArrowRight /></Tool>
      <button type="button" ref={mobileTabs} className="db-mobile-count" aria-haspopup="dialog" aria-label={'Обзор вкладок, открыто ' + session.tabs.length} onClick={() => dialog.current?.showModal()}><span>{session.tabs.length}</span></button>
      <Tool label="Новая вкладка" onClick={newTab}><Plus /></Tool>
    </div>
    <dialog className="db-switcher" ref={dialog} aria-label="Обзор вкладок" onClose={() => mobileTabs.current?.focus()}>
      <header><h2><SquareStack size={20} /> Вкладки</h2><Tool label="Скрыть обзор" onClick={() => dialog.current?.close()}><X size={19} /></Tool></header>
      <div className="db-switch-list">{session.tabs.map((item, index) => <div className="db-switch-row" key={item.id}>
        <button onClick={() => focusTab(item.id)} aria-label={`Вкладка ${index + 1} — ${titleFor(item.url)}`} aria-current={item.id === tab.id ? 'page' : undefined}><Layers2 size={17} /><span>{titleFor(item.url)}</span></button>
        <Tool label={'Закрыть вкладку «' + titleFor(item.url) + '»'} onClick={() => close(item.id)}><X size={16} /></Tool>
      </div>)}</div><button className="db-switch-new" onClick={newTab}><Plus size={17} /> Новая вкладка</button>
      <button className="db-switch-new" onClick={() => void toggleFullscreen()}><FullIcon size={17}/> {fullLabel}</button>
    </dialog>
  </section>
}
