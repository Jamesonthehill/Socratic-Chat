import "@testing-library/jest-dom/vitest";
import { afterEach, vi } from "vitest";
import { cleanup } from "@testing-library/react";
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});
Element.prototype.scrollIntoView = vi.fn();

// jsdom does not provide the CSS and SVG measurements Highcharts uses for layout.
window.CSS ??= {};
window.CSS.supports ??= () => false;
SVGElement.prototype.getBBox ??= function () {
  return { x: 0, y: 0, width: this.textContent.length * 7, height: 12 };
};

// jsdom does not implement the browser's native dialog methods.
HTMLDialogElement.prototype.showModal = function () {
  this.setAttribute("open", "");
};
HTMLDialogElement.prototype.close = function () {
  this.removeAttribute("open");
};
