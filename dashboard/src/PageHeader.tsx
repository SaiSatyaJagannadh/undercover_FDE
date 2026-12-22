import type { ReactNode } from "react";

/** The same header on every page: what the page is for, and its actions. */
export function PageHeader({
  title,
  purpose,
  children,
}: Readonly<{ title: string; purpose: string; children?: ReactNode }>) {
  return (
    <div className="page-header">
      <div>
        <h2>{title}</h2>
        <p className="purpose">{purpose}</p>
      </div>
      {children && <div className="page-actions">{children}</div>}
    </div>
  );
}
