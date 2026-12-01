import React, { useEffect, useState } from "react";
import axios from "axios";
import { Outlet, Link, useLocation } from "react-router-dom";
import { Activity, TrendingUp, PlayCircle, Layers, Settings, Menu, X, Tv, Newspaper, FlaskConical, ShieldCheck, Microscope } from "lucide-react";

const Layout = () => {
  const location = useLocation();
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [mt5Connected, setMt5Connected] = useState(null);

  useEffect(() => {
    const check = async () => {
      try {
        const { data } = await axios.get(`${process.env.REACT_APP_BACKEND_URL}/api/mt5/status`);
        setMt5Connected(data?.connected === true);
      } catch {
        setMt5Connected(false);
      }
    };
    check();
    const id = setInterval(check, 30000);
    return () => clearInterval(id);
  }, []);

  const navItems = [
    { path: "/", label: "Dashboard", icon: Activity },
    { path: "/backtesting", label: "Backtesting", icon: TrendingUp },
    { path: "/live-trading",  label: "Live Trading",  icon: PlayCircle },
    { path: "/paper-trading", label: "Paper Trading", icon: FlaskConical },
    { path: "/replay-tv",     label: "Replay TV",     icon: Tv },
    { path: "/news", label: "News", icon: Newspaper },
    { path: "/strategies", label: "Strategies", icon: Layers },
    { path: "/strategy-validation", label: "Validation", icon: ShieldCheck },
    { path: "/strategy-lab", label: "Strategy Lab", icon: Microscope },
    { path: "/settings", label: "Settings", icon: Settings },
  ];

  return (
    <div className="flex h-screen overflow-hidden">
      {/* Sidebar */}
      <aside
        className={`bg-gradient-to-b from-[#0f1629] to-[#1a2236] border-r border-white/10 transition-all duration-300 ${
          sidebarOpen ? "w-64" : "w-20"
        }`}
        data-testid="sidebar"
      >
        <div className="flex flex-col h-full">
          {/* Logo */}
          <div className="p-6 border-b border-white/10 flex items-center justify-between">
            {sidebarOpen && (
              <div className="flex items-center gap-3">
                <div className="w-10 h-10 bg-gradient-to-br from-emerald-400 to-cyan-500 rounded-lg flex items-center justify-center">
                  <TrendingUp className="w-6 h-6 text-white" />
                </div>
                <div>
                  <h1 className="text-xl font-bold text-white">MSI-Meta5</h1>
                  <p className="text-xs text-gray-400">Trading System</p>
                </div>
              </div>
            )}
            <button
              onClick={() => setSidebarOpen(!sidebarOpen)}
              className="p-2 hover:bg-white/5 rounded-lg transition-colors"
              data-testid="toggle-sidebar-btn"
            >
              {sidebarOpen ? (
                <X className="w-5 h-5 text-gray-400" />
              ) : (
                <Menu className="w-5 h-5 text-gray-400" />
              )}
            </button>
          </div>

          {/* Navigation */}
          <nav className="flex-1 p-4 space-y-2" data-testid="navigation">
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive = location.pathname === item.path;
              return (
                <Link
                  key={item.path}
                  to={item.path}
                  className={`flex items-center gap-3 px-4 py-3 rounded-lg transition-all ${
                    isActive
                      ? "bg-gradient-to-r from-emerald-500/20 to-cyan-500/20 text-emerald-300 border border-emerald-500/30"
                      : "text-gray-400 hover:bg-white/5 hover:text-white"
                  }`}
                  data-testid={`nav-${item.label.toLowerCase().replace(' ', '-')}`}
                >
                  <Icon className="w-5 h-5 flex-shrink-0" />
                  {sidebarOpen && <span className="font-medium">{item.label}</span>}
                </Link>
              );
            })}
          </nav>

          {/* Footer */}
          <div className="p-4 border-t border-white/10">
            <div className={`${sidebarOpen ? 'px-4' : 'px-2'} py-2 rounded-lg border ${mt5Connected ? 'bg-emerald-500/10 border-emerald-500/30' : 'bg-red-500/10 border-red-500/30'}`}>
              <div className={`flex ${sidebarOpen ? 'flex-col' : 'flex-col items-center'} gap-1`}>
                <span className={`text-xs font-semibold ${mt5Connected ? 'text-emerald-300' : 'text-red-300'}`}>
                  {mt5Connected === null ? "MT5..." : mt5Connected ? "MT5 Connected" : "MT5 Disconnected"}
                </span>
              </div>
            </div>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex-1 overflow-auto bg-gradient-to-br from-[#0a0e27] to-[#1a1f3a]">
        <Outlet />
      </main>
    </div>
  );
};

export default Layout;
