import { Component, type ErrorInfo, type ReactNode } from "react";
import { Notice, PageHeader, Toolbar } from "./ui";

interface Props {
  children: ReactNode;
  /** What to show instead of the crashed content; gets a function that tries again. */
  fallback: (retry: () => void) => ReactNode;
}

interface State {
  failed: boolean;
}

/**
 * Keeps one broken screen from blanking the whole application. Give it a `key` that changes with the page
 * (the shell uses the URL path), so moving to another page always starts fresh.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false };

  static getDerivedStateFromError(): State {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Screen failed to render", error, info.componentStack);
  }

  retry = () => this.setState({ failed: false });

  render() {
    return this.state.failed ? this.props.fallback(this.retry) : this.props.children;
  }
}

/** The fallback inside the shell: the menu stays usable, only the page area shows this. */
export function PageCrashed({ retry }: { retry: () => void }) {
  return (
    <>
      <PageHeader title="This page could not be shown" />
      <Notice kind="fail">
        Something went wrong while drawing this page. Nothing was changed or sent. Try again, or choose another page
        from the menu; if it keeps happening, tell IT which page and what you clicked.
      </Notice>
      <Toolbar>
        <button type="button" className="btn" onClick={retry}>Try again</button>
        <button type="button" className="btn btn-ghost" onClick={() => window.location.reload()}>Reload the page</button>
      </Toolbar>
    </>
  );
}

/** Last resort outside the shell (sign-in, start-up): a plain message and a reload button. */
export function AppCrashed() {
  return (
    <div className="splash">
      <Notice kind="fail">
        The HR Command Centre could not start.{" "}
        <button type="button" className="btn btn-small" onClick={() => window.location.reload()}>Reload</button>
      </Notice>
    </div>
  );
}
