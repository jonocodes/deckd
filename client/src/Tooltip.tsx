/** Accessible tooltip for icon-only chrome controls. Injects its handlers
 * onto the child via ``cloneElement``, so the control keeps its own semantics. */
import {
  cloneElement,
  forwardRef,
  isValidElement,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  version as reactVersion,
} from "react";
import type {
  CSSProperties,
  KeyboardEvent,
  ReactElement,
  TouchEvent,
} from "react";

const HOVER_DELAY_MS = 200;
const LONG_PRESS_MS = 500;
const AUTO_DISMISS_MS = 4000;
// React 19 moved an element's ref into its props; reading either on the
// wrong version logs a dev warning.
const REF_IN_PROPS = Number(reactVersion.split(".")[0]) >= 19;

export interface TooltipProps {
  /** Must match the control's ``aria-label`` so sighted and screen-reader users get the same name. */
  label: string;
  children: ReactElement;
}

/** The forwarded ref resolves to the wrapped control's DOM node. */
export const Tooltip = forwardRef<HTMLElement, TooltipProps>(function Tooltip(
  { label, children },
  forwardedRef,
) {
  const id = useId();
  const tooltipId = `tooltip-${id}`;
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const hoverTimer = useRef<number | null>(null);
  const longPressTimer = useRef<number | null>(null);
  const autoDismissTimer = useRef<number | null>(null);
  const touchActive = useRef(false);
  const hostRef = useRef<HTMLElement | null>(null);

  const clearTimers = useCallback(() => {
    if (hoverTimer.current !== null) {
      window.clearTimeout(hoverTimer.current);
      hoverTimer.current = null;
    }
    if (longPressTimer.current !== null) {
      window.clearTimeout(longPressTimer.current);
      longPressTimer.current = null;
    }
    if (autoDismissTimer.current !== null) {
      window.clearTimeout(autoDismissTimer.current);
      autoDismissTimer.current = null;
    }
  }, []);

  const measure = useCallback(() => {
    const el = hostRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    setPos({ left: rect.left + rect.width / 2, top: rect.top });
  }, []);

  const show = useCallback(() => {
    measure();
    clearTimers();
    setOpen(true);
    autoDismissTimer.current = window.setTimeout(() => {
      setOpen(false);
      autoDismissTimer.current = null;
    }, AUTO_DISMISS_MS);
  }, [clearTimers, measure]);

  const hide = useCallback(() => {
    clearTimers();
    setOpen(false);
  }, [clearTimers]);

  useEffect(() => clearTimers, [clearTimers]);

  useEffect(() => {
    if (!open) return;
    const onReflow = () => measure();
    window.addEventListener("scroll", onReflow, true);
    window.addEventListener("resize", onReflow);
    return () => {
      window.removeEventListener("scroll", onReflow, true);
      window.removeEventListener("resize", onReflow);
    };
  }, [open, measure]);

  const onPointerEnter = useCallback(() => {
    // Delayed so the tooltip doesn't flash as the cursor crosses the page.
    hoverTimer.current = window.setTimeout(() => {
      hoverTimer.current = null;
      show();
    }, HOVER_DELAY_MS);
  }, [show]);

  const onPointerLeave = useCallback(() => {
    if (touchActive.current) return; // touch release handler dismisses
    hide();
  }, [hide]);

  const onFocus = useCallback(() => {
    // Immediate: a keyboard user is asking what the control does.
    show();
  }, [show]);

  const onBlur = useCallback(() => {
    hide();
  }, [hide]);

  const onKeyDown = useCallback(
    (e: KeyboardEvent) => {
      if (e.key === "Escape" && open) {
        e.stopPropagation();
        hide();
      }
    },
    [hide, open],
  );

  const onTouchStart = useCallback(
    (_e: TouchEvent) => {
      touchActive.current = true;
      longPressTimer.current = window.setTimeout(() => {
        longPressTimer.current = null;
        show();
      }, LONG_PRESS_MS);
    },
    [show],
  );

  const onTouchEnd = useCallback(() => {
    if (longPressTimer.current !== null) {
      window.clearTimeout(longPressTimer.current);
      longPressTimer.current = null;
    }
    touchActive.current = false;
    hide();
  }, [hide]);

  if (!isValidElement(children)) {
    throw new Error("Tooltip: children must be a single React element");
  }
  const childProps = children.props as Record<string, unknown>;
  const setHostRef = (node: HTMLElement | null) => {
    hostRef.current = node;
  };
  const childRef = REF_IN_PROPS
    ? childProps.ref
    : (children as unknown as { ref?: unknown }).ref;
  const combinedRef = chainRefs([forwardedRef, childRef, setHostRef]);
  const augmented = cloneElement(children as ReactElement<Record<string, unknown>>, {
    "aria-describedby": open ? tooltipId : undefined,
    ref: combinedRef,
    onPointerEnter: chain(childProps.onPointerEnter, onPointerEnter),
    onPointerLeave: chain(childProps.onPointerLeave, onPointerLeave),
    onFocus: chain(childProps.onFocus, onFocus),
    onBlur: chain(childProps.onBlur, onBlur),
    onKeyDown: chain(childProps.onKeyDown, onKeyDown),
    onTouchStart: chain(childProps.onTouchStart, onTouchStart),
    onTouchEnd: chain(childProps.onTouchEnd, onTouchEnd),
  });

  const style: CSSProperties | undefined =
    open && pos
      ? { left: `${pos.left}px`, top: `${pos.top}px` }
      : undefined;

  return (
    <>
      {augmented}
      {open ? (
        <span
          id={tooltipId}
          role="tooltip"
          className="tooltip-floating"
          aria-hidden="false"
          style={style}
        >
          {label}
        </span>
      ) : null}
    </>
  );
});

function chain(existing: unknown, added: (...args: never[]) => void): (...args: never[]) => void {
  if (typeof existing === "function") {
    return (...args: never[]) => {
      (existing as (...a: never[]) => void)(...args);
      added(...args);
    };
  }
  return added;
}

function chainRefs(refs: Array<unknown>): (node: HTMLElement | null) => void {
  const observers = refs.filter((r) => r != null).map((ref) => {
    if (typeof ref === "function") {
      return ref as (node: HTMLElement | null) => void;
    }
    if (typeof ref === "object" && ref !== null && "current" in ref) {
      const refObj = ref as { current: HTMLElement | null };
      return (node: HTMLElement | null) => {
        refObj.current = node;
      };
    }
    return () => {};
  });
  if (observers.length === 0) return () => {};
  if (observers.length === 1) return observers[0];
  return (node) => {
    for (const o of observers) o(node);
  };
}
