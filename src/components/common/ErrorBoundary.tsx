import React from 'react';

interface ErrorBoundaryProps {
  fallback: React.ReactNode;
  /** A new value gives the children another chance, e.g. after fresh data arrives. */
  resetKey?: unknown;
  children: React.ReactNode;
}

/** Keeps one malformed, model-written visual (or a chunk that fails to load) from taking the page down. */
export class ErrorBoundary extends React.Component<ErrorBoundaryProps, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidUpdate(previous: ErrorBoundaryProps) {
    if (this.state.failed && previous.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }

  render() {
    return this.state.failed ? this.props.fallback : this.props.children;
  }
}
