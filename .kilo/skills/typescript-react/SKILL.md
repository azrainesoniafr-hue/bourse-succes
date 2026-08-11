---
name: typescript-react
description: TypeScript React best practices — types stricts, hooks, composants réutilisables
---

# TypeScript React Skill

## Standards de qualité

### Type Safety (OBLIGATOIRE)
- `strict: true` dans `tsconfig.json` — pas de compromis
- Types stricts, jamais `any`
- Props typées avec des interfaces ou types nommés

### Composants
```typescript
// Good
interface MetricsPanelProps {
  balance: number;
  equity: number;
  profit: number;
  marginUsed: number;
}

// Éviter les props spreading non typées
```

### Hooks personnalisés
- Un fichier par hook (`useMetricCalculations.ts`, `usePositions.ts`)
- Types de retour explicites
- Gestion d'erreur explicite

### API Calls
- Tous les appels API dans `frontend/src/api/`
- Typage des réponses avec des interfaces
- Gestion d'erreur centralisée (toast + state)

### Pages principales
```
frontend/src/pages/
  Dashboard.tsx       — métriques, equity curve
  LiveTrading.jsx     — positions live, exécution
  PaperTrading.jsx   — paper trading mode
  Backtesting.jsx     — lanceurs de backtests
  StrategyValidation.jsx — validation walk-forward
  Optimization.jsx   — optimisation paramètres
  Settings.jsx        — configuration
  Strategies.jsx      — gestion stratégies
```

### Composants réutilisables
- Layout, Navigation (sidebar)
- Charts (TradingChart avec LightweightCharts)
- UI components (shadcn/ui dans `components/ui/`)
- MetricsPanel, ValidationChart, ValidationLeaderboard