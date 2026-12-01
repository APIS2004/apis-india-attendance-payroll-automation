import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { App } from "./App";
import { AuthProvider } from "./auth/AuthContext";
import { AppCrashed, ErrorBoundary } from "./components/ErrorBoundary";
import { FeedbackProvider } from "./components/feedback";
import "./styles.css";
import "./interaction.css";
import "./modules.css";
import "./analytics.css";
import "./payroll.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary fallback={() => <AppCrashed />}>
      <BrowserRouter basename={import.meta.env.BASE_URL}>
        <AuthProvider>
          <FeedbackProvider>
            <App />
          </FeedbackProvider>
        </AuthProvider>
      </BrowserRouter>
    </ErrorBoundary>
  </StrictMode>,
);
