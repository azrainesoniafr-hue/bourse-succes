import { lazy, Suspense } from "react";
import "@/App.css";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import Layout from "@/components/Layout";
import { Skeleton } from "@/components/ui/skeleton";

// Lazy load all pages for better performance
const Dashboard = lazy(() => import("@/pages/Dashboard"));
const Backtesting = lazy(() => import("@/pages/Backtesting"));
const LiveTrading = lazy(() => import("@/pages/LiveTrading"));
const Strategies = lazy(() => import("@/pages/Strategies"));
const Settings = lazy(() => import("@/pages/Settings"));
const PaperTrading = lazy(() => import("@/pages/PaperTrading"));
const ReplayTV = lazy(() => import("@/pages/ReplayTV"));
const News = lazy(() => import("@/pages/News"));
const StrategyValidation = lazy(() => import("@/pages/StrategyValidation"));
const StrategyLab = lazy(() => import("@/pages/StrategyLab"));
// Loading fallback component
const PageLoader = () => (
  <div className="p-8 space-y-4">
    <Skeleton className="h-8 w-64" />
    <Skeleton className="h-64 w-full" />
    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
      <Skeleton className="h-32" />
      <Skeleton className="h-32" />
      <Skeleton className="h-32" />
    </div>
  </div>
);

function App() {
  return (
    <div className="App">
      <BrowserRouter>
        <Suspense fallback={<PageLoader />}>
          <Routes>
            <Route path="/" element={<Layout />}>
              <Route index element={<Dashboard />} />
              <Route path="backtesting" element={<Backtesting />} />
              <Route path="live-trading" element={<LiveTrading />} />
              <Route path="paper-trading" element={<PaperTrading />} />
              <Route path="replay-tv" element={<ReplayTV />} />
              <Route path="news" element={<News />} />
              <Route path="strategies" element={<Strategies />} />
              <Route path="settings" element={<Settings />} />
              <Route path="strategy-validation" element={<StrategyValidation />} />
              <Route path="strategy-lab" element={<StrategyLab />} />
            </Route>
          </Routes>
        </Suspense>
      </BrowserRouter>
    </div>
  );
}

export default App;
