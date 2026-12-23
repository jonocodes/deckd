import type { ServerWindowListEntry } from "./protocol";
import { Icon } from "./Icon";

export type RunningWindowsListProps = {
  /** ``undefined`` until the daemon's first ``running_windows`` frame lands. */
  windows: ServerWindowListEntry[] | undefined;
  onRowTap?: (windowId: string) => void;
  /** Set while the session is locked: the daemon refuses raises, so the
   *  rows are replaced by a message naming the host to unlock. */
  lockedHost?: string | null;
};

export function RunningWindowsList({ windows, onRowTap, lockedHost }: RunningWindowsListProps) {
  if (lockedHost) {
    return (
      <div className="windows" role="region" aria-label="running programs">
        <div className="windows-empty">
          {`Screen locked — unlock ${lockedHost} to switch windows.`}
        </div>
      </div>
    );
  }
  if (windows === undefined) {
    return (
      <div className="windows" role="region" aria-label="running programs">
        <div className="windows-empty">running programs: unsupported on this platform</div>
      </div>
    );
  }
  if (windows.length === 0) {
    return (
      <div className="windows" role="region" aria-label="running programs">
        <div className="windows-empty">no running programs</div>
      </div>
    );
  }
  return (
    <div className="windows" role="region" aria-label="running programs">
      <ul className="windows-list">
        {windows.map((entry) => (
          <RunningWindowRow
            key={entry.window_id}
            entry={entry}
            onTap={onRowTap ? () => onRowTap(entry.window_id) : undefined}
          />
        ))}
      </ul>
    </div>
  );
}

function RunningWindowRow({
  entry,
  onTap,
}: {
  entry: ServerWindowListEntry;
  onTap?: () => void;
}) {
  const icon = entry.icon ?? undefined;
  const interactive = Boolean(onTap);
  return (
    <li
      className={`windows-row${interactive ? " windows-row-interactive" : ""}`}
      data-window-id={entry.window_id}
      onClick={onTap}
      onKeyDown={
        onTap
          ? (e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onTap();
              }
            }
          : undefined
      }
      tabIndex={interactive ? 0 : undefined}
      role={interactive ? "button" : undefined}
      aria-label={interactive ? `raise ${entry.label}` : undefined}
    >
      {icon ? (
        <Icon icon={icon} className="windows-row-icon" />
      ) : (
        // An empty icon slot would make the label the first grid child,
        // landing it in the narrow icon column where it truncates.
        <Icon
          icon={{ source: "lucide", name: "app-window" }}
          className="windows-row-icon windows-row-icon-fallback"
        />
      )}
      <span className="windows-row-label">{entry.label}</span>
    </li>
  );
}