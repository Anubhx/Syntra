import "@testing-library/jest-dom/vitest";

// jsdom doesn't implement ResizeObserver, which ReactFlow uses to measure its container.
class ResizeObserverMock {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = globalThis.ResizeObserver || ResizeObserverMock;
