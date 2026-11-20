const adminMenu = $("admin-menu");
const menuItems = () => [...adminMenu.querySelectorAll('[role="menuitem"]')].filter((b) => !b.disabled && b.getClientRects().length);

function setMenu(open) {
  if (!open && adminMenu.contains(document.activeElement)) $("admin-open").focus({ preventScroll: true });
  adminMenu.hidden = !open;
  $("admin-open").setAttribute("aria-expanded", String(open));
  if (open) menuItems()[0]?.focus({ preventScroll: true });
}

$("admin-open").onclick = () => setMenu(adminMenu.hidden);
adminMenu.addEventListener("click", (e) => {
  const item = e.target.closest('[role="menuitem"]');
  // The menu stays open while the folder picker is up, so its waiting label and then the new path show.
  if (item?.id === "change-folder") adminMenu.focus({ preventScroll: true });
  else if (item) setMenu(false);
});
window.addEventListener("resize", () => adminMenu.hidden || setMenu(false));

const MENU_MOVES = { ArrowDown: (at) => at + 1, ArrowUp: (at) => Math.max(at, 0) - 1, Home: () => 0, End: () => -1 };
$("admin").addEventListener("keydown", (e) => {
  if (adminMenu.hidden) return;
  // The page's own keys would act behind the menu: arrows move through the grid, Esc closes the photo.
  e.stopPropagation();
  if (e.key === "Escape" || e.key === "Tab") {
    if (e.key === "Escape") e.preventDefault();
    return setMenu(false);
  }
  if (!MENU_MOVES[e.key]) return;
  e.preventDefault();
  const items = menuItems();
  items.at(MENU_MOVES[e.key](items.indexOf(document.activeElement)) % items.length)?.focus();
});

// The press that closes the menu only closes it, so it never also opens the photo or presses the button under it.
let swallowClick = false;
document.addEventListener(
  "pointerdown",
  (e) => {
    swallowClick = !adminMenu.hidden && !$("admin").contains(e.target);
    if (!swallowClick) return;
    setMenu(false);
    if (scroller.contains(e.target)) dismissing = true;
  },
  true,
);
const swallow = (e) => {
  if (!swallowClick) return;
  if (e.type === "click") swallowClick = false;
  e.preventDefault();
  e.stopPropagation();
};
document.addEventListener("mousedown", swallow, true);
document.addEventListener("click", swallow, true);
document.addEventListener("keydown", () => (swallowClick = false), true);
