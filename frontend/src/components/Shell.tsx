import { Activity, ChartColumn, ClipboardList, FlaskConical, LayoutDashboard, PlusSquare, ShieldCheck, Workflow } from 'lucide-react'
import { useEffect, useRef } from 'react'
import { Link, NavLink, Outlet, useLocation } from 'react-router-dom'
import { useHealth } from '../api/queries'
import { Badge } from './ui'

const navigation = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/requests/new', label: 'New request', icon: PlusSquare },
  { to: '/requests', label: 'Request history', icon: ClipboardList },
  { to: '/approvals', label: 'Approvals', icon: ShieldCheck },
  { to: '/audit', label: 'Audit explorer', icon: Activity },
  { to: '/scenarios', label: 'Demo scenarios', icon: FlaskConical },
  { to: '/evaluation', label: 'Evaluation', icon: ChartColumn },
]

export function Shell() {
  const health = useHealth()
  const { pathname } = useLocation()
  const previousPath = useRef(pathname)
  const main = useRef<HTMLElement>(null)
  useEffect(() => {
    if (previousPath.current === pathname) return
    previousPath.current = pathname
    const scrollRoot = document.scrollingElement ?? document.documentElement
    scrollRoot.scrollTop = 0
    main.current?.focus({ preventScroll: true })
  }, [pathname])
  return <div className="shell">
    <a className="skip-link" href="#main">Skip to content</a>
    <aside className="sidebar">
      <Link className="brand" to="/">
        <span className="brand-icon"><Workflow size={21} aria-hidden /></span>
        <span>Customer Escalation<br />&amp; Refund Resolver</span>
      </Link>
      <nav aria-label="Workspace" className="navigation">
        {navigation.map(({ to, label, icon: Icon }) =>
          <NavLink key={to} to={to} end>
            <Icon size={18} aria-hidden /><span>{label}</span>
          </NavLink>,
        )}
      </nav>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <span className="workspace-label">Support workspace</span>
        <div className="environment">
          <Badge>Synthetic demo</Badge>
          <span role="status"><Badge tone={health.isError ? 'danger' : health.isSuccess ? 'success' : 'neutral'}>
            {health.isError ? 'API unavailable' : health.isSuccess ? 'API connected' : 'Checking API'}
          </Badge></span>
        </div>
      </header>
      <main ref={main} id="main" tabIndex={-1} className="content"><Outlet /></main>
    </div>
  </div>
}
