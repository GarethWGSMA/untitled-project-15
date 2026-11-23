// Builder-internal: forwards runtime AND Vite build errors to the App Builder
// popup. Imported FIRST (before App) so its listeners register before App can
// fail to load — otherwise a build error in App would stop the reporter from
// ever running on the initial load.
import './error-reporter';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import BuiltWithBadge from './BuiltWithBadge';
import './index.css';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
    {/* Builder-internal: "Built with Understand Tech" attribution.
        Rendered as a sibling of <App /> so it's visible on every
        route regardless of how the agent structures the app. */}
    <BuiltWithBadge />
  </StrictMode>,
);
