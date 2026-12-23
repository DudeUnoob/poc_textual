import { useEffect, useRef, useState } from "react";

type Tip = { text: string; keys: string[] };

/** One tooltip for the page, drawn from the title of what is under the pointer or in focus, with
    data-keys as its shortcut. Without JavaScript the browser shows the title itself. */
export function Tips() {
  const box = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<Tip>();
  const on = useRef<HTMLElement>(undefined);
  useEffect(() => {
    let wait: ReturnType<typeof setTimeout> | undefined;
    let last = 0;
    // The title is empty while the pointer is over its element, so the browser does not draw a
    // second tooltip, and goes back unless the page changed it in the meantime.
    let held: { el: HTMLElement; title: string } | undefined;
    const give = () => {
      if (held?.el.getAttribute("title") === "") held.el.title = held.title;
      held = undefined;
    };
    const hide = () => {
      clearTimeout(wait);
      if (on.current) last = Date.now();
      on.current = undefined;
      setTip(undefined);
    };
    const show = (el: HTMLElement, text: string) => {
      const label = el.querySelector<HTMLElement>("span");
      // In the open sidebar the name is already on the screen.
      if (!text || (label && label.offsetWidth > 1 && label.textContent === text)) return;
      on.current = el;
      setTip({ text, keys: el.dataset.keys?.split(" ") ?? [] });
    };
    const find = (target: EventTarget | null) =>
      target instanceof Element ? target.closest<HTMLElement>("[title]") : null;
    const over = (e: PointerEvent) => {
      if (e.pointerType !== "mouse") return;
      const el = find(e.target);
      if (el && el === held?.el && !el.title) return;
      hide();
      give();
      if (!el?.title) return;
      const title = el.title;
      held = { el, title };
      el.title = "";
      // Moving along a toolbar does not start the wait again.
      wait = setTimeout(() => show(el, title), Date.now() - last < 300 ? 0 : 450);
    };
    const focus = (e: FocusEvent) => {
      const el = find(e.target);
      hide();
      if (el?.matches(":focus-visible")) show(el, held?.el === el ? held.title : el.title);
    };
    const key = (e: KeyboardEvent) => e.key === "Escape" && hide();
    document.addEventListener("pointerover", over);
    document.addEventListener("pointerdown", hide);
    document.addEventListener("focusin", focus);
    document.addEventListener("focusout", hide);
    document.addEventListener("keydown", key);
    window.addEventListener("scroll", hide, true);
    return () => {
      clearTimeout(wait);
      give();
      document.removeEventListener("pointerover", over);
      document.removeEventListener("pointerdown", hide);
      document.removeEventListener("focusin", focus);
      document.removeEventListener("focusout", hide);
      document.removeEventListener("keydown", key);
      window.removeEventListener("scroll", hide, true);
    };
  }, []);
  useEffect(() => {
    const el = box.current;
    if (!el?.showPopover) return;
    if (!tip || !on.current) {
      if (el.matches(":popover-open")) el.hidePopover();
      return;
    }
    el.showPopover();
    const at = on.current.getBoundingClientRect(),
      own = el.getBoundingClientRect(),
      rail = on.current.closest(".side");
    const left = rail ? at.right + 10 : at.left + at.width / 2 - own.width / 2;
    const below = at.bottom + 7;
    const top = rail
      ? at.top + at.height / 2 - own.height / 2
      : below + own.height > innerHeight - 6
        ? at.top - own.height - 7
        : below;
    el.style.left = Math.max(6, Math.min(left, innerWidth - own.width - 6)) + "px";
    el.style.top = Math.max(6, top) + "px";
  }, [tip]);
  return (
    <div ref={box} className="tip" popover="manual" aria-hidden="true">
      {tip?.text}
      {!!tip?.keys.length && (
        <span>
          {tip.keys.map((key) => (
            <kbd key={key}>{key}</kbd>
          ))}
        </span>
      )}
    </div>
  );
}
