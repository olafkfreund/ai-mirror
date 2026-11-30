// Extract complete visible text nodes from the top-level light DOM.
function readViewport() {
  const limit = 65536;
  const elementLimit = 2400;
  const excluded = "input,textarea,select,[contenteditable],script,style,noscript,iframe,canvas,svg";
  const failed = {error: "visibility"};
  if (!document.hasFocus() || document.visibilityState !== "visible" || !document.body ||
      !chrome.dom?.openOrClosedShadowRoot || !visualViewport || visualViewport.scale !== 1 ||
      visualViewport.offsetLeft !== 0 || visualViewport.offsetTop !== 0) return failed;

  const bounds = {left: 0, top: 0, right: document.documentElement.clientWidth,
                  bottom: document.documentElement.clientHeight};
  const solid = /^rgb\(\d+, \d+, \d+\)$/;
  const inside = (r, outer) => r.left >= outer.left && r.top >= outer.top &&
    r.right <= outer.right && r.bottom <= outer.bottom;
  const overlaps = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  const backing = new Map();
  const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_ELEMENT);
  let element = walker.currentNode;
  do {
    if (backing.size === elementLimit) return failed;
    const style = getComputedStyle(element);
    const rect = element.getBoundingClientRect();
    const painting = style.display !== "none" && style.visibility === "visible" && Number(style.opacity) !== 0;
    if (painting && ((element instanceof HTMLElement && chrome.dom.openOrClosedShadowRoot(element)) ||
        element.matches(":modal, :popover-open") || element.localName.includes("-") ||
        style.transform !== "none" || style.translate !== "none" || style.rotate !== "none" ||
        style.scale !== "none" || style.filter !== "none" || style.backdropFilter !== "none" ||
        style.perspective !== "none" || style.clipPath !== "none" || style.maskImage !== "none" ||
        style.animationName !== "none" || style.boxShadow !== "none" || style.textShadow !== "none" ||
        (style.outlineStyle !== "none" && style.outlineWidth !== "0px") ||
        style.clip !== "auto" || style.mixBlendMode !== "normal" ||
        style.transitionDuration.split(",").some(value => parseFloat(value) > 0) ||
        ["::before", "::after"].some(part => !["none", "normal"].includes(getComputedStyle(element, part).content)))) {
      return failed;
    }
    backing.set(element, {rect, style, painting});
  } while ((element = walker.nextNode()));

  function visible(node, rect) {
    const parent = node.parentElement;
    const fill = backing.get(parent).style.webkitTextFillColor;
    if (!solid.test(fill)) return false;
    if (rect.width <= 0 || rect.height <= 0 || !inside(rect, bounds)) return false;
    let background;
    for (let ancestor = parent; ancestor; ancestor = ancestor.parentElement) {
      const {style, painting, rect: box} = backing.get(ancestor);
      if (!painting || Number(style.opacity) !== 1 || style.contentVisibility !== "visible" ||
          style.webkitTextSecurity !== "none") return false;
      if (!background) {
        if (style.backgroundImage !== "none") return false;
        if (solid.test(style.backgroundColor)) background = style.backgroundColor;
        else if (style.backgroundColor !== "rgba(0, 0, 0, 0)") return false;
      }
      if (ancestor !== document.documentElement && ancestor !== document.body) {
        const left = box.left + ancestor.clientLeft, top = box.top + ancestor.clientTop;
        if (style.overflowX !== "visible" && (rect.left < left || rect.right > left + ancestor.clientWidth)) return false;
        if (style.overflowY !== "visible" && (rect.top < top || rect.bottom > top + ancestor.clientHeight)) return false;
      }
    }
    if (!background || background === fill) return false;
    for (const [other, {rect: box, painting}] of backing) {
      if (painting && box.width > 0 && box.height > 0 && !other.contains(node) && overlaps(rect, box)) return false;
    }
    const top = document.elementFromPoint((rect.left + rect.right) / 2, (rect.top + rect.bottom) / 2);
    return top === parent;
  }

  const range = document.createRange();
  const text = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const encoder = new TextEncoder();
  let value = "", bytes = 0, count = 0, boxes = 0;
  for (let node = text.nextNode(); node; node = text.nextNode()) {
    if (++count > elementLimit * 2) return failed;
    const parent = node.parentElement;
    if (!parent || parent.closest(excluded) || !node.data.trim()) continue;
    range.selectNodeContents(node);
    const rectangles = [...range.getClientRects()];
    boxes += rectangles.length;
    if (boxes > elementLimit) return failed;
    if (!rectangles.length || !rectangles.every(rect => visible(node, rect))) continue;
    if (value) {
      if (bytes === limit) return {text: value, truncated: true};
      value += "\n";
      bytes++;
    }
    for (const character of node.data) {
      const length = encoder.encode(character).length;
      if (bytes + length > limit) return {text: value, truncated: true};
      value += character;
      bytes += length;
    }
  }
  return {text: value, truncated: false};
}
