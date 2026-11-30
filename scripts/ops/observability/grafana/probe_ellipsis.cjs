"use strict";

/**
 * Shared ellipsis / overflow probe for Node unit tests and Playwright.
 * page.evaluate cannot close over module scope — callers inject
 * `probeEllipsis.toString()` as `probeEllipsisSource`.
 */
function probeEllipsis(element, {tolerance = 2} = {}) {
  if (!element) {
    return {
      truncated: true,
      reason: "missing-element",
      textOverflow: null,
      scrollWidth: null,
      clientWidth: null,
      scrollHeight: null,
      clientHeight: null,
    };
  }
  const style = getComputedStyle(element);
  const textOverflow = (style.textOverflow || "").toLowerCase();
  const overflowX = (style.overflowX || "").toLowerCase();
  const scrollWidth = element.scrollWidth;
  const clientWidth = element.clientWidth;
  const scrollHeight = element.scrollHeight;
  const clientHeight = element.clientHeight;
  const horizontalOverflow =
    Number.isFinite(scrollWidth) &&
    Number.isFinite(clientWidth) &&
    scrollWidth > clientWidth + tolerance;
  const verticalOverflow =
    Number.isFinite(scrollHeight) &&
    Number.isFinite(clientHeight) &&
    scrollHeight > clientHeight + tolerance;
  const ellipsisStyle =
    textOverflow.includes("ellipsis") &&
    (horizontalOverflow || overflowX === "hidden" || overflowX === "clip");
  let reason = null;
  if (ellipsisStyle) reason = "text-overflow-ellipsis";
  else if (horizontalOverflow) reason = "scrollWidth";
  else if (verticalOverflow) reason = "scrollHeight";
  return {
    truncated: Boolean(ellipsisStyle || horizontalOverflow),
    reason,
    textOverflow,
    overflowX,
    scrollWidth,
    clientWidth,
    scrollHeight,
    clientHeight,
    horizontalOverflow,
    verticalOverflow,
  };
}

module.exports = {probeEllipsis};
