import {
  Activity,
  CircleHelp,
  Command,
  Inbox,
  LayoutDashboard,
  LockKeyhole,
  Settings,
  ShieldCheck,
  Sparkles,
  UsersRound,
} from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import type { SystemHealth } from "../api/client";
import { StatusIndicator } from "./StatusIndicator";

interface AppShellProps {
  health: SystemHealth;
}

const navigation = [
  { to: "/", label: "Overview", icon: LayoutDashboard, end: true },
  { to: "/inbox", label: "Inbox", icon: Inbox },
  { to: "/vip-senders", label: "VIP senders", icon: UsersRound },
];

export function AppShell({ health }: AppShellProps) {
  return (
    <div className="app-shell">
      <aside className="sidebar">
        <NavLink className="brand" to="/" aria-label="MessageMind home">
          <span className="brand-mark">
            <Command size={20} strokeWidth={2.2} />
          </span>
          <span className="brand-wordmark">
            <span>message<span className="brand-highlight">mind</span></span>
            <span className="brand-caption">PERSONAL MAIL INTELLIGENCE</span>
          </span>
        </NavLink>

        <div className="workspace-switcher">
          <span className="workspace-avatar">M</span>
          <span className="workspace-copy">
            <strong>Personal workspace</strong>
            <span>Single account</span>
          </span>
          <span className="workspace-dot" aria-hidden="true" />
        </div>

        <nav className="sidebar-nav" aria-label="Main navigation">
          <span className="nav-section-label">WORKSPACE</span>
          {navigation.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              aria-label={label}
              className={({ isActive }) =>
                `nav-link${isActive ? " nav-link-active" : ""}`
              }
            >
              <Icon size={18} strokeWidth={1.8} />
              <span>{label}</span>
              {label === "Inbox" && <span className="nav-soon">API soon</span>}
            </NavLink>
          ))}

          <span className="nav-section-label nav-section-spaced">PREFERENCES</span>
          <NavLink
            to="/settings"
            className={({ isActive }) =>
              `nav-link${isActive ? " nav-link-active" : ""}`
            }
          >
            <Settings size={18} strokeWidth={1.8} />
            <span>Settings</span>
          </NavLink>
        </nav>

        <div className="sidebar-bottom">
          <div className="privacy-card">
            <div className="privacy-icon">
              <ShieldCheck size={17} />
            </div>
            <div>
              <strong>Private by design</strong>
              <p>Read-only Gmail access. Your inbox stays yours.</p>
            </div>
          </div>
          <div className="sidebar-health">
            <span className="sidebar-health-dot" />
            <span>Backend</span>
            <StatusIndicator state={health.backend} compact />
          </div>
          <a
            className="sidebar-help"
            href="https://github.com/Mehret-araya/MessageMind-AI"
            target="_blank"
            rel="noreferrer"
          >
            <CircleHelp size={16} />
            Project repository
          </a>
        </div>
      </aside>

      <main className="main-panel">
        <header className="topbar">
          <div className="mobile-brand">
            <span className="brand-mark">
              <Command size={18} />
            </span>
            <strong>message<span className="brand-highlight">mind</span></strong>
          </div>
          <div className="breadcrumb">
            <span>Workspace</span>
            <span className="breadcrumb-divider">/</span>
            <span className="breadcrumb-current">Personal inbox</span>
          </div>
          <div className="topbar-actions">
            <span className="read-only-badge">
              <LockKeyhole size={13} />
              Read-only
            </span>
            <span className="topbar-avatar" aria-label="Personal workspace">
              M
            </span>
          </div>
        </header>

        <div className="page-content">
          <Outlet />
        </div>

        <footer className="app-footer">
          <span><Sparkles size={13} /> MessageMind AI</span>
          <span>Thoughtful email, without giving up control.</span>
          <span><Activity size={13} /> v0.1</span>
        </footer>
      </main>
    </div>
  );
}
