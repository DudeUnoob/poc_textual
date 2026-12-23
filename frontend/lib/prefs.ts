/** What this browser remembers about the look of the Workbench. Nothing here reaches the server. */
type Name = "theme" | "side" | "side-wide" | "strip" | "letter-keys";

declare global {
  interface Window {
    /** Defined by BOOT, so the first paint and every later change go through the same code. */
    applyPrefs?: () => void;
  }
}

/** Runs in the head, before the first paint, so a page never flashes the wrong theme. The browser
    drops the fade between pages when the window is resized during it, which is not an error. */
export const BOOT = `(window.applyPrefs=function(){
var d=document.documentElement,get=function(k){try{return localStorage.getItem(k)}catch(e){return null}};
var old=d.getAttribute("data-theme");
["theme","side","side-wide"].forEach(function(k){var v=get(k);v?d.setAttribute("data-"+k,v):d.removeAttribute("data-"+k)});
if(old!==d.getAttribute("data-theme")){d.setAttribute("data-still","");void d.offsetHeight;setTimeout(function(){d.removeAttribute("data-still")},80)}
var s=parseInt(get("strip"),10);s>0?d.style.setProperty("--strip",s+"px"):d.style.removeProperty("--strip");
var t=get("theme"),c={light:"#e4f0d0",dark:"#0f1317"};
document.querySelectorAll('meta[name="theme-color"]').forEach(function(m){m.content=c[t]||c[m.media.indexOf("dark")>0?"dark":"light"]});
})();
["pageswap","pagereveal"].forEach(function(n){addEventListener(n,function(e){
var v=e.viewTransition;v&&[v.ready,v.finished].forEach(function(p){p.catch(function(){})})})})`;

export function pref(name: Name): string | null {
  try {
    return localStorage.getItem(name);
  } catch {
    return null;
  }
}
export function setPref(name: Name, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(name);
    else localStorage.setItem(name, value);
  } catch {
    /* Without storage a choice lasts until the page changes. */
  }
  window.applyPrefs?.();
}

/** The sidebar has one state for ordinary pages and one for pages that give the scan the room. */
export function sideIsOpen() {
  const { side, sideWide } = document.documentElement.dataset;
  return document.querySelector(".app.rail") ? sideWide === "open" : side !== "rail";
}
export function toggleSide() {
  const open = sideIsOpen();
  if (document.querySelector(".app.rail")) setPref("side-wide", open ? null : "open");
  else setPref("side", open ? "rail" : null);
  return !open;
}
