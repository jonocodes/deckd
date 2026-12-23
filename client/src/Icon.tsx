import { useEffect, useState } from "react";
import { icons as lucideIcons } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import type { Icon as IconRef } from "./protocol";
import { desktopIconUrl, loadSimpleIcons } from "./icons";

const lucideByName = lucideIcons as Record<string, LucideIcon>;

function toPascal(name: string): string {
  return name
    .split("-")
    .filter(Boolean)
    .map((w) => w[0].toUpperCase() + w.slice(1))
    .join("");
}

function MissingIcon({ icon, className }: { icon: IconRef; className?: string }) {
  return (
    <span
      className={className}
      data-icon-missing=""
      title={`unknown icon: ${icon.source}:${icon.name}`}
    >
      ⬚
    </span>
  );
}

function SimpleBrandIcon({ icon, className }: { icon: IconRef; className?: string }) {
  // Keyed by name so a name change reads as unresolved without a synchronous
  // reset in the effect (which would cascade a render).
  const [resolved, setResolved] = useState<{ name: string; path: string | null } | null>(null);

  useEffect(() => {
    let alive = true;
    loadSimpleIcons().then((bySlug) => {
      if (!alive) return;
      const si = bySlug.get(icon.name);
      setResolved({ name: icon.name, path: si ? si.path : null });
    });
    return () => {
      alive = false;
    };
  }, [icon.name]);

  if (!resolved || resolved.name !== icon.name) {
    return <span className={className} aria-hidden />;
  }
  if (resolved.path) {
    return (
      <svg className={className} viewBox="0 0 24 24" fill="currentColor" aria-hidden>
        <path d={resolved.path} />
      </svg>
    );
  }
  return <MissingIcon icon={icon} className={className} />;
}

function DesktopAppIcon({ icon, className }: { icon: IconRef; className?: string }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <MissingIcon icon={icon} className={className} />;
  return (
    <img
      className={className}
      data-icon-source="desktop"
      src={desktopIconUrl(icon.name)}
      alt=""
      aria-hidden
      draggable={false}
      onError={() => setFailed(true)}
    />
  );
}

export function Icon({ icon, className }: { icon: IconRef; className?: string }) {
  if (icon.source === "lucide") {
    const Glyph = lucideByName[toPascal(icon.name)];
    if (Glyph) return <Glyph className={className} aria-hidden />;
    return <MissingIcon icon={icon} className={className} />;
  }
  if (icon.source === "simple-icons") {
    return <SimpleBrandIcon icon={icon} className={className} />;
  }
  if (icon.source === "desktop") {
    // Keyed by name so a changed id retries rather than staying "failed".
    return <DesktopAppIcon key={icon.name} icon={icon} className={className} />;
  }
  return <MissingIcon icon={icon} className={className} />;
}
