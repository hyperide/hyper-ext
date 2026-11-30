/**
 * Shared keyboard handler for design-mode element navigation.
 *
 * Used by both SaaS editor (useHotkeysSetup.ts) and VS Code extension
 * (iframe-interaction.ts). Handles:
 * - Tab/Shift+Tab: sibling navigation with wrapping
 * - Delete/Backspace: delete selected elements (300ms debounce)
 * - Enter: select all direct children (150ms debounce)
 * - Shift+Enter: select parent element
 * - Escape: clear selection
 *
 * Uses NodeMap-based navigation (fiber tree structure).
 */

import type { NodeMapEntry, SourceLocation } from '../element-tracing/types';

/**
 * Lookup interface for NodeMap-based keyboard navigation.
 * Keyboard handler uses fiber tree structure for element navigation.
 */
export interface NodeMapLookup {
  /** Get NodeMapEntry by nodeRef */
  getEntry: (nodeRef: string) => NodeMapEntry | null;
  /** Find DOM element by source location (for keyboard navigation focus) */
  findDOMElement: (source: SourceLocation, itemIndex: number) => HTMLElement | null;
}

interface KeyboardHandlerCallbacks {
  onSelectElement: (id: string, itemIndex?: number | null) => void;
  onSelectMultiple: (ids: string[]) => void;
  onClearSelection: () => void;
  onDeleteElements: (ids: string[]) => void;
  onDuplicateElement?: (id: string) => void;
}

// ============================================================================
// NodeMap-based navigation (fiber tree structure)
// ============================================================================

/** Find parent nodeRef from the node map. */
export function findParentNodeRef(nodeRef: string, lookup: NodeMapLookup): string | null {
  const entry = lookup.getEntry(nodeRef);
  return entry?.parentRef ?? null;
}

/** Find direct child nodeRefs from the node map. */
export function findDirectChildNodeRefs(nodeRef: string, lookup: NodeMapLookup): string[] {
  const entry = lookup.getEntry(nodeRef);
  return entry?.children ?? [];
}

/** Find next/prev sibling nodeRef from parent's children, with wrapping. */
export function findSiblingNodeRef(nodeRef: string, direction: 'next' | 'prev', lookup: NodeMapLookup): string | null {
  const entry = lookup.getEntry(nodeRef);
  if (!entry?.parentRef) return null;

  const parent = lookup.getEntry(entry.parentRef);
  if (!parent) return null;

  const siblings = parent.children;
  const currentIndex = siblings.indexOf(nodeRef);
  if (currentIndex === -1) return null;

  let targetIndex: number;
  if (direction === 'prev') {
    targetIndex = currentIndex === 0 ? siblings.length - 1 : currentIndex - 1;
  } else {
    targetIndex = currentIndex === siblings.length - 1 ? 0 : currentIndex + 1;
  }

  return siblings[targetIndex] ?? null;
}

/**
 * Plain Tab / Shift+Tab. Ctrl/Alt/Meta+Tab belong to the host (VS Code editor switching, OS
 * window switching) and stay unconsumed so the iframe forwarder can relay them to the parent.
 */
function isSiblingNavigationKey(e: KeyboardEvent): boolean {
  return e.key === 'Tab' && !e.ctrlKey && !e.metaKey && !e.altKey;
}

/**
 * Every rendered occurrence of `loc`, in document order. Stops when the lookup runs out or starts
 * falling back to the first occurrence for an absent index (the extension's lookup does).
 */
function listOccurrences(loc: SourceLocation, lookup: NodeMapLookup): HTMLElement[] {
  const found: HTMLElement[] = [];
  for (
    let el = lookup.findDOMElement(loc, 0);
    el && !found.includes(el);
    el = lookup.findDOMElement(loc, found.length)
  ) {
    found.push(el);
  }
  return found;
}

/** True when `probe` lies strictly between `a` and `b` in document order. */
function liesBetween(a: HTMLElement, b: HTMLElement, probe: HTMLElement): boolean {
  const [first, last] = a.compareDocumentPosition(b) & a.DOCUMENT_POSITION_FOLLOWING ? [a, b] : [b, a];
  return (
    Boolean(first.compareDocumentPosition(probe) & first.DOCUMENT_POSITION_FOLLOWING) &&
    Boolean(last.compareDocumentPosition(probe) & last.DOCUMENT_POSITION_PRECEDING)
  );
}

/**
 * The occurrence index of the sibling that lives in the same rendered .map() row as the `selected`
 * element, or undefined when that cannot be proven from the DOM.
 *
 * Only provable pairs are matched: the sibling must have as many occurrences as the selected
 * element (rows that render both), and its occurrence nearest to `selected` on the side it sits in
 * source order must have no other occurrence of either element in between. Occurrence ordinals are
 * not used as row numbers (an omitted sibling shifts them) and DOM parents are not used (fragment
 * rows share one parent). Static siblings (one occurrence), conditionally omitted ones and
 * mismatched counts yield undefined, i.e. the same unindexed select Tab always did; the nodeMap
 * alone cannot attribute such an element to a row.
 */
function siblingInstanceInRow(
  selected: HTMLElement,
  selectedOccurrences: HTMLElement[],
  targetOccurrences: HTMLElement[],
  targetPrecedes: boolean,
): number | undefined {
  if (targetOccurrences.length !== selectedOccurrences.length) return undefined;

  const side = targetPrecedes ? selected.DOCUMENT_POSITION_PRECEDING : selected.DOCUMENT_POSITION_FOLLOWING;
  const onSide = targetOccurrences.filter((el) => selected.compareDocumentPosition(el) & side);
  const nearest = targetPrecedes ? onSide[onSide.length - 1] : onSide[0];
  if (!nearest) return undefined;

  const others = [...selectedOccurrences, ...targetOccurrences].filter((el) => el !== selected && el !== nearest);
  return others.some((el) => liesBetween(selected, nearest, el)) ? undefined : targetOccurrences.indexOf(nearest);
}

/**
 * Select the next/prev sibling of `selectedId`. When the selected element sits in a .map() row,
 * its row index is carried to the sibling that has an instance in that row (same intent as
 * Shift+Enter); dropping it would make findElementsByRef match every row of a mapped list. The
 * element itself (an only child) keeps its row. Without a provable row the index is omitted.
 */
function selectAdjacentSibling(
  selectedId: string,
  direction: 'next' | 'prev',
  selectedItemIndices: Record<string, number | null> | undefined,
  callbacks: KeyboardHandlerCallbacks,
  lookup: NodeMapLookup,
): void {
  const targetRef = findSiblingNodeRef(selectedId, direction, lookup);
  if (!targetRef) return;

  const row = selectedItemIndices?.[selectedId];
  const selectedEntry = lookup.getEntry(selectedId);
  const targetLoc = lookup.getEntry(targetRef)?.loc;
  if (row == null || targetRef === selectedId || !selectedEntry || !targetLoc) {
    callbacks.onSelectElement(targetRef, row);
    return;
  }

  const selectedOccurrences = listOccurrences(selectedEntry.loc, lookup);
  const selectedEl = selectedOccurrences[row];
  const siblings = (selectedEntry.parentRef && lookup.getEntry(selectedEntry.parentRef)?.children) || [];
  const targetPrecedes = siblings.indexOf(targetRef) < siblings.indexOf(selectedId);
  const instance = selectedEl
    ? siblingInstanceInRow(selectedEl, selectedOccurrences, listOccurrences(targetLoc, lookup), targetPrecedes)
    : undefined;
  callbacks.onSelectElement(targetRef, instance);
}

// ============================================================================
// Handler configuration
// ============================================================================

interface DesignKeydownConfig {
  getState: () => {
    selectedIds: string[];
    activeInstanceId?: string | null;
    /** itemIndex per selected nodeRef — used by Shift+Enter to pin parent to the correct .map() row */
    selectedItemIndices?: Record<string, number | null>;
  };
  getDocument: () => Document | null;
  callbacks: KeyboardHandlerCallbacks;
  /** If provided, handler only fires when this returns true */
  isDesignMode?: () => boolean;
  /** NodeMap lookup for fiber-based navigation */
  nodeMapLookup: NodeMapLookup;
}

/**
 * Create a keydown handler for design-mode element navigation.
 * Returns the handler function and a dispose function to clear timers.
 *
 * The handler returns true if the event was consumed.
 */
export function createDesignKeydownHandler(config: DesignKeydownConfig): {
  handler: (e: KeyboardEvent) => boolean;
  dispose: () => void;
} {
  const { getState, getDocument, callbacks, isDesignMode, nodeMapLookup } = config;

  let deleteDebounceTime = 0;
  let enterDebounceTimer: ReturnType<typeof setTimeout> | null = null;

  function isTypingTarget(target: EventTarget | null): boolean {
    if (!target || !(target instanceof HTMLElement)) return false;
    const tag = target.tagName;
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
  }

  function handler(e: KeyboardEvent): boolean {
    if (isDesignMode && !isDesignMode()) return false;
    if (isTypingTarget(e.target)) return false;

    const { selectedIds, selectedItemIndices } = getState();
    const selectedId = selectedIds[0];
    if (!selectedId) {
      // Escape with no selection
      if (e.key === 'Escape') {
        callbacks.onClearSelection();
        return true;
      }
      return false;
    }

    const doc = getDocument();
    if (!doc) return false;

    // === Escape: clear selection ===
    if (e.key === 'Escape') {
      e.preventDefault();
      callbacks.onClearSelection();
      return true;
    }

    // === Tab/Shift+Tab: sibling navigation ===
    if (isSiblingNavigationKey(e)) {
      e.preventDefault();
      selectAdjacentSibling(selectedId, e.shiftKey ? 'prev' : 'next', selectedItemIndices, callbacks, nodeMapLookup);
      return true;
    }

    // === Delete/Backspace: delete elements ===
    if (e.key === 'Delete' || e.key === 'Backspace') {
      if (selectedIds.length === 0) return false;

      const now = Date.now();
      if (now - deleteDebounceTime < 300) {
        return true; // Swallow event during debounce
      }

      e.preventDefault();
      deleteDebounceTime = now;
      callbacks.onDeleteElements(selectedIds);
      return true;
    }

    // === Enter / Shift+Enter: child/parent navigation ===
    if (e.key === 'Enter') {
      e.preventDefault();

      if (enterDebounceTimer) {
        clearTimeout(enterDebounceTimer);
      }

      const shiftKey = e.shiftKey;
      enterDebounceTimer = setTimeout(() => {
        const { selectedIds: freshIds, selectedItemIndices } = getState();
        const freshId = freshIds[0];
        if (!freshId) return;

        if (shiftKey) {
          const parentRef = findParentNodeRef(freshId, nodeMapLookup);
          if (parentRef) {
            const itemIndex = selectedItemIndices?.[freshId];
            callbacks.onSelectElement(parentRef, itemIndex);
          } else {
            callbacks.onClearSelection();
          }
        } else {
          const childRefs = findDirectChildNodeRefs(freshId, nodeMapLookup);
          if (childRefs.length > 0) {
            callbacks.onSelectMultiple(childRefs);
          }
        }
      }, 150);

      return true;
    }

    // === Cmd+D / Ctrl+D: duplicate selected element ===
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'd' && !e.shiftKey) {
      if (callbacks.onDuplicateElement) {
        e.preventDefault();
        callbacks.onDuplicateElement(selectedId);
        return true;
      }
    }

    return false;
  }

  function dispose(): void {
    if (enterDebounceTimer) {
      clearTimeout(enterDebounceTimer);
      enterDebounceTimer = null;
    }
  }

  return { handler, dispose };
}
