// 只展开与定位现有区域，不触发计算、授权或保存。
export function locateStage(id: string): boolean {
  const area = document.getElementById(id);
  if (!area) return false;
  for (let node: HTMLElement | null = area; node; node = node.parentElement) {
    if (node instanceof HTMLDetailsElement) node.open = true;
  }
  if (!area.getClientRects().length) return false;
  area.tabIndex = -1;
  area.style.scrollMarginTop = '90px';
  area.scrollTop = 0;
  area.focus({ preventScroll: true });
  area.scrollIntoView({ block: 'start' });
  return true;
}
