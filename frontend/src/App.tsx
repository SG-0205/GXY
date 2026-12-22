import { lazy, Suspense, useRef } from 'react'
import { HashRouter, Link, Navigate, NavLink, Route, Routes } from 'react-router'
import { Empty, Loading } from './components/States'
import { useTheme, type Theme } from './lib/theme'

const FundsPage = lazy(() => import('./pages/FundsPage'))
const IndexPage = lazy(() => import('./pages/IndexPage'))
const CollectPage = lazy(() => import('./pages/CollectPage'))

export default function App() {
  const [theme, setTheme] = useTheme()
  const main = useRef<HTMLElement>(null)
  return (
    // Routage par fragment : les liens profonds marchent quel que soit le serveur de fichiers.
    <HashRouter>
      <button type="button" className="skip" onClick={() => main.current?.focus()}>
        Aller au contenu
      </button>
      <header className="topbar">
        <Link to="/fonds" className="wordmark">
          GXY <span>portefeuilles 13F</span>
        </Link>
        <nav aria-label="Navigation principale">
          <NavLink to="/fonds">Fonds</NavLink>
          <NavLink to="/indices">Indices</NavLink>
          <NavLink to="/collecte">Collecte</NavLink>
        </nav>
        <label className="theme">
          <span className="sr-only">Thème</span>
          <select value={theme} onChange={(event) => setTheme(event.target.value as Theme)}>
            <option value="auto">Thème auto</option>
            <option value="light">Clair</option>
            <option value="dark">Sombre</option>
          </select>
        </label>
      </header>
      <main ref={main} tabIndex={-1}>
        <Suspense fallback={<Loading />}>
          <Routes>
            <Route path="/" element={<Navigate to="/fonds" replace />} />
            <Route path="/fonds/:cik?" element={<FundsPage />} />
            <Route path="/indices" element={<IndexPage />} />
            <Route path="/collecte" element={<CollectPage />} />
            <Route
              path="*"
              element={
                <Empty title="Page introuvable.">
                  <p>
                    <Link to="/fonds">Retour aux fonds</Link>
                  </p>
                </Empty>
              }
            />
          </Routes>
        </Suspense>
      </main>
    </HashRouter>
  )
}
