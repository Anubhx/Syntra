import "@testing-library/jest-dom/vitest";

// jsdom doesn't implement ResizeObserver, which ReactFlow uses to measure its container.
class ResizeObserverMock {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = globalThis.ResizeObserver || ResizeObserverMock;

// jsdom doesn't implement IntersectionObserver, which Framer Motion uses for whileInView reveals.
class IntersectionObserverMock {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.IntersectionObserver = globalThis.IntersectionObserver || IntersectionObserverMock;
