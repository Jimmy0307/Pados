// SPDX-License-Identifier: AGPL-3.0-only
// A part of the page that fails while it is drawn is replaced by a message; the rest of the Control Center goes on working.
import { Component, type ReactElement, type ReactNode } from "react";
import { useT } from "./i18n";

type ErrorGuardProps = { children: ReactNode; fallback: ReactNode; page?: string };

export class ErrorGuard extends Component<ErrorGuardProps, { failed: boolean }> {
  override state = { failed: false };
  static getDerivedStateFromError(): { failed: boolean } { return { failed: true }; }
  // Another page is tried again. (A React key would do that too, but it would also drop what the pages remember.)
  override componentDidUpdate(before: ErrorGuardProps): void { if (this.state.failed && before.page !== this.props.page) this.setState({ failed: false }); }
  override render(): ReactNode { return this.state.failed ? this.props.fallback : this.props.children; }
}

export function PageFailed(): ReactElement {
  const t = useT();
  return <section className="control-card" role="alert" data-testid="page-failed"><h1>{t("shell.failed")}</h1><p>{t("shell.failed.detail")}</p>
    <button className="control-button" type="button" onClick={() => window.location.reload()}>{t("ctl.refresh")}</button></section>;
}
