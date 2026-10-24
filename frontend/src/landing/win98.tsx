/** A Windows 98 window: the bevelled frame, the blue title bar, its buttons. Dragging and stacking are the caller's. */
import type { CSSProperties, HTMLAttributes, ReactNode } from "react";

export function Win98Window({
  title,
  icon,
  active = true,
  onClose,
  onMinimize,
  titleBar,
  className = "",
  style,
  children,
  ...rest
}: {
  title: string;
  icon?: string;
  active?: boolean;
  onClose?: () => void;
  onMinimize?: () => void;
  /** handlers on the title bar (dragging, keyboard moves) */
  titleBar?: HTMLAttributes<HTMLDivElement>;
  className?: string;
  style?: CSSProperties;
  children: ReactNode;
} & Omit<HTMLAttributes<HTMLDivElement>, "title">) {
  return (
    <div className={`rl-win ${className}`} style={style} {...rest}>
      <div className={`rl-win-title${active ? "" : " is-inactive"}`} {...titleBar}>
        {icon && (
          <span className="rl-win-icon" aria-hidden>
            {icon}
          </span>
        )}
        <span className="rl-win-name">{title}</span>
        <span className="rl-win-buttons">
          {onMinimize && (
            <button type="button" className="rl-win-btn" onClick={onMinimize} aria-label={`Minimize ${title}`}>
              <span aria-hidden>_</span>
            </button>
          )}
          {onClose && (
            <button type="button" className="rl-win-btn" onClick={onClose} aria-label={`Close ${title}`}>
              <span aria-hidden>×</span>
            </button>
          )}
        </span>
      </div>
      <div className="rl-win-body">{children}</div>
    </div>
  );
}

/** A sunken Windows 98 progress bar of blocks (value 0–1). */
export function Progress({ value, label }: { value: number; label: string }) {
  return (
    <div className="rl-progress" role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(value * 100)}>
      <div className="rl-progress-fill" style={{ width: `${Math.round(value * 100)}%` }} />
    </div>
  );
}
