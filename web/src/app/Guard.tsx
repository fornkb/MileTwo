/* A page whose code does not load, or that fails while it is drawn, says so and offers the way
   out. Without this, React would leave an empty screen. */

import { Component, type ReactNode } from "react";

export class Guard extends Component<{ children: ReactNode }, { broken: boolean }> {
  override state = { broken: false };
  static getDerivedStateFromError = () => ({ broken: true });
  override render() {
    if (!this.state.broken) return this.props.children;
    return (
      <main className="empty">
        <h1>This page did not load</h1>
        <p>Check your connection, then load it again.</p>
        <button className="primary" onClick={() => location.reload()}>
          Load it again
        </button>
      </main>
    );
  }
}
