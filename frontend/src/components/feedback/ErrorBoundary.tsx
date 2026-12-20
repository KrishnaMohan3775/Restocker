import { Component, type ErrorInfo, type ReactNode } from "react";

import { ErrorState } from "@/components/feedback/ErrorState";

/** Keeps a rendering failure inside one page instead of blanking the whole application. */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Page render failed:", error, info.componentStack);
  }

  componentDidUpdate(prev: { resetKey?: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null }); // navigation resets
  }

  render() {
    if (this.state.error) {
      return (
        <ErrorState
          title="This page could not be displayed"
          message="An unexpected error occurred while rendering. Try again, or open another section."
          onRetry={() => this.setState({ error: null })}
        />
      );
    }
    return this.props.children;
  }
}
