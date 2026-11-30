import { describe, expect, it, type Mock, mock } from 'bun:test';
import type { NodeMapEntry } from '../element-tracing/types';
import {
  createDesignKeydownHandler,
  findDirectChildNodeRefs,
  findParentNodeRef,
  findSiblingNodeRef,
  type NodeMapLookup,
} from './keyboard-handler';

// ============================================================================
// NodeMap-based navigation tests
// ============================================================================

function makeEntry(overrides: Partial<NodeMapEntry> & { nodeRef: string }): NodeMapEntry {
  return {
    tag: 'div',
    loc: { fileName: 'App.tsx', line: 1, column: 0 },
    endLoc: { fileName: 'App.tsx', line: 1, column: 10 },
    parentRef: null,
    children: [],
    isComponent: false,
    fingerprint: 'abc',
    ...overrides,
  };
}

function createLookup(entries: NodeMapEntry[]): NodeMapLookup {
  const map = new Map(entries.map((e) => [e.nodeRef, e]));
  return {
    getEntry: (ref) => map.get(ref) ?? null,
    findDOMElement: () => null,
  };
}

describe('findParentNodeRef', () => {
  it('returns parentRef from node map entry', () => {
    const lookup = createLookup([
      makeEntry({ nodeRef: 'App.tsx:0', children: ['App.tsx:1'] }),
      makeEntry({ nodeRef: 'App.tsx:1', parentRef: 'App.tsx:0' }),
    ]);

    expect(findParentNodeRef('App.tsx:1', lookup)).toBe('App.tsx:0');
  });

  it('returns null when entry has no parent', () => {
    const lookup = createLookup([makeEntry({ nodeRef: 'App.tsx:0' })]);

    expect(findParentNodeRef('App.tsx:0', lookup)).toBeNull();
  });

  it('returns null when nodeRef not found in map', () => {
    const lookup = createLookup([]);

    expect(findParentNodeRef('nonexistent', lookup)).toBeNull();
  });
});

describe('findDirectChildNodeRefs', () => {
  it('returns children from node map entry', () => {
    const lookup = createLookup([makeEntry({ nodeRef: 'App.tsx:0', children: ['App.tsx:1', 'App.tsx:2'] })]);

    expect(findDirectChildNodeRefs('App.tsx:0', lookup)).toEqual(['App.tsx:1', 'App.tsx:2']);
  });

  it('returns empty array when entry has no children', () => {
    const lookup = createLookup([makeEntry({ nodeRef: 'App.tsx:0' })]);

    expect(findDirectChildNodeRefs('App.tsx:0', lookup)).toEqual([]);
  });

  it('returns empty array when nodeRef not found', () => {
    const lookup = createLookup([]);

    expect(findDirectChildNodeRefs('nonexistent', lookup)).toEqual([]);
  });
});

describe('findSiblingNodeRef', () => {
  const lookup = createLookup([
    makeEntry({ nodeRef: 'App.tsx:0', children: ['App.tsx:1', 'App.tsx:2', 'App.tsx:3'] }),
    makeEntry({ nodeRef: 'App.tsx:1', parentRef: 'App.tsx:0' }),
    makeEntry({ nodeRef: 'App.tsx:2', parentRef: 'App.tsx:0' }),
    makeEntry({ nodeRef: 'App.tsx:3', parentRef: 'App.tsx:0' }),
  ]);

  it('finds next sibling', () => {
    expect(findSiblingNodeRef('App.tsx:1', 'next', lookup)).toBe('App.tsx:2');
  });

  it('finds previous sibling', () => {
    expect(findSiblingNodeRef('App.tsx:3', 'prev', lookup)).toBe('App.tsx:2');
  });

  it('wraps around: last to first', () => {
    expect(findSiblingNodeRef('App.tsx:3', 'next', lookup)).toBe('App.tsx:1');
  });

  it('wraps around: first to last', () => {
    expect(findSiblingNodeRef('App.tsx:1', 'prev', lookup)).toBe('App.tsx:3');
  });

  it('returns null when entry has no parent', () => {
    expect(findSiblingNodeRef('App.tsx:0', 'next', lookup)).toBeNull();
  });

  it('returns null when nodeRef not found', () => {
    expect(findSiblingNodeRef('nonexistent', 'next', lookup)).toBeNull();
  });

  it('returns null when nodeRef not in parent children list', () => {
    const brokenLookup = createLookup([
      makeEntry({ nodeRef: 'App.tsx:0', children: ['App.tsx:2'] }),
      makeEntry({ nodeRef: 'App.tsx:1', parentRef: 'App.tsx:0' }),
    ]);

    expect(findSiblingNodeRef('App.tsx:1', 'next', brokenLookup)).toBeNull();
  });
});

// ============================================================================
// createDesignKeydownHandler — Shift+Enter and Enter integration
// ============================================================================

function makeKeyEvent(key: string, opts: Partial<KeyboardEventInit> = {}): KeyboardEvent {
  return new KeyboardEvent('keydown', {
    key,
    bubbles: true,
    cancelable: true,
    ...opts,
  });
}

describe('createDesignKeydownHandler — Shift+Enter (select parent)', () => {
  const parentRef = 'App.tsx:1:0';
  const childRef = 'App.tsx:5:4';

  const lookup = createLookup([
    makeEntry({ nodeRef: parentRef, loc: { fileName: 'App.tsx', line: 1, column: 0 }, children: [childRef] }),
    makeEntry({ nodeRef: childRef, loc: { fileName: 'App.tsx', line: 5, column: 4 }, parentRef }),
  ]);

  it('calls onSelectElement with parentRef when Shift+Enter pressed on child', async () => {
    const onSelectElement = mock(() => {});
    const onClearSelection = mock(() => {});

    const { handler, dispose } = createDesignKeydownHandler({
      getState: () => ({ selectedIds: [childRef] }),
      getDocument: () => document,
      callbacks: {
        onSelectElement,
        onSelectMultiple: mock(() => {}),
        onClearSelection,
        onDeleteElements: mock(() => {}),
      },
      isDesignMode: () => true,
      nodeMapLookup: lookup,
    });

    const consumed = handler(makeKeyEvent('Enter', { shiftKey: true }));
    expect(consumed).toBe(true);

    // wait for 150ms debounce
    await new Promise((r) => setTimeout(r, 200));

    expect(onSelectElement).toHaveBeenCalledWith(parentRef, undefined);
    expect(onClearSelection).not.toHaveBeenCalled();
    dispose();
  });

  it('passes child itemIndex to onSelectElement when selectedItemIndices is in state', async () => {
    const onSelectElement = mock(() => {});
    const onClearSelection = mock(() => {});

    const { handler, dispose } = createDesignKeydownHandler({
      getState: () => ({ selectedIds: [childRef], selectedItemIndices: { [childRef]: 3 } }),
      getDocument: () => document,
      callbacks: {
        onSelectElement,
        onSelectMultiple: mock(() => {}),
        onClearSelection,
        onDeleteElements: mock(() => {}),
      },
      isDesignMode: () => true,
      nodeMapLookup: lookup,
    });

    handler(makeKeyEvent('Enter', { shiftKey: true }));
    await new Promise((r) => setTimeout(r, 200));

    // Parent must receive same row index (3) as the child — pins the rect to the correct instance
    expect(onSelectElement).toHaveBeenCalledWith(parentRef, 3);
    dispose();
  });

  it('calls onClearSelection when Shift+Enter pressed on element with no parent', async () => {
    const onSelectElement = mock(() => {});
    const onClearSelection = mock(() => {});

    const { handler, dispose } = createDesignKeydownHandler({
      getState: () => ({ selectedIds: [parentRef] }),
      getDocument: () => document,
      callbacks: {
        onSelectElement,
        onSelectMultiple: mock(() => {}),
        onClearSelection,
        onDeleteElements: mock(() => {}),
      },
      isDesignMode: () => true,
      nodeMapLookup: lookup,
    });

    handler(makeKeyEvent('Enter', { shiftKey: true }));
    await new Promise((r) => setTimeout(r, 200));

    expect(onSelectElement).not.toHaveBeenCalled();
    expect(onClearSelection).toHaveBeenCalled();
    dispose();
  });
});

describe('createDesignKeydownHandler — Enter (select children)', () => {
  const parentRef = 'App.tsx:1:0';
  const child1Ref = 'App.tsx:5:4';
  const child2Ref = 'App.tsx:6:4';

  const lookup = createLookup([
    makeEntry({ nodeRef: parentRef, children: [child1Ref, child2Ref] }),
    makeEntry({ nodeRef: child1Ref, parentRef }),
    makeEntry({ nodeRef: child2Ref, parentRef }),
  ]);

  it('calls onSelectMultiple with children when Enter pressed', async () => {
    const onSelectMultiple = mock(() => {});

    const { handler, dispose } = createDesignKeydownHandler({
      getState: () => ({ selectedIds: [parentRef] }),
      getDocument: () => document,
      callbacks: {
        onSelectElement: mock(() => {}),
        onSelectMultiple,
        onClearSelection: mock(() => {}),
        onDeleteElements: mock(() => {}),
      },
      isDesignMode: () => true,
      nodeMapLookup: lookup,
    });

    handler(makeKeyEvent('Enter', { shiftKey: false }));
    await new Promise((r) => setTimeout(r, 200));

    expect(onSelectMultiple).toHaveBeenCalledWith([child1Ref, child2Ref]);
    dispose();
  });
});

// ============================================================================
// createDesignKeydownHandler — Tab / Shift+Tab (sibling navigation)
// ============================================================================

describe('createDesignKeydownHandler — Tab / Shift+Tab (select sibling)', () => {
  // Tree: root -> [header, feed, footer]; feed -> [card]; a second tree holds a cousin.
  // Every distractor a broken handler could jump to (child, parent, cousin) is present.
  const root = 'App.tsx:1:0';
  const header = 'App.tsx:2:2';
  const feed = 'App.tsx:3:2';
  const footer = 'App.tsx:4:2';
  const card = 'App.tsx:5:4';
  const other = 'Other.tsx:1:0';
  const cousin = 'Other.tsx:2:2';
  const loneParent = 'Lone.tsx:1:0';
  const loneChild = 'Lone.tsx:2:2';

  /**
   * Lookup over a DOM fixture that mirrors the extension's `domNodeMapLookup.findDOMElement`:
   * an out-of-range occurrence index falls back to the first occurrence instead of returning null.
   */
  function domLookup(base: NodeMapLookup, occurrencesByLine: Record<number, HTMLElement[]>): NodeMapLookup {
    return {
      getEntry: base.getEntry,
      findDOMElement: (source, itemIndex) => {
        const occurrences = occurrencesByLine[source.line] ?? [];
        return occurrences[itemIndex] ?? occurrences[0] ?? null;
      },
    };
  }

  // header and feed are rendered once per .map() row (5 rows: each row is a container holding one
  // header and one feed); footer is a static element in its own container (1 occurrence).
  // Everything lives under one root so document order is defined, as in a real page.
  const at = (line: number): NodeMapEntry['loc'] => ({ fileName: 'App.tsx', line, column: 0 });
  const pageRoot = document.createElement('div');
  const rows = Array.from({ length: 5 }, () => {
    const container = pageRoot.appendChild(document.createElement('div'));
    const rowHeader = container.appendChild(document.createElement('div'));
    const rowFeed = container.appendChild(document.createElement('div'));
    return { rowHeader, rowFeed };
  });
  const staticFooter = pageRoot.appendChild(document.createElement('div')).appendChild(document.createElement('div'));
  const base = createLookup([
    makeEntry({ nodeRef: root, children: [header, feed, footer] }),
    makeEntry({ nodeRef: header, parentRef: root, loc: at(2) }),
    makeEntry({ nodeRef: feed, parentRef: root, children: [card], loc: at(3) }),
    makeEntry({ nodeRef: footer, parentRef: root, loc: at(4) }),
    makeEntry({ nodeRef: card, parentRef: feed, loc: at(5) }),
    makeEntry({ nodeRef: other, children: [cousin] }),
    makeEntry({ nodeRef: cousin, parentRef: other }),
    makeEntry({ nodeRef: loneParent, children: [loneChild] }),
    makeEntry({ nodeRef: loneChild, parentRef: loneParent }),
  ]);
  const lookup = domLookup(base, {
    2: rows.map((row) => row.rowHeader),
    3: rows.map((row) => row.rowFeed),
    4: [staticFooter],
  });

  interface Harness {
    handler: (e: KeyboardEvent) => boolean;
    dispose: () => void;
    onSelectElement: Mock<(id: string, itemIndex?: number | null) => void>;
    onClearSelection: Mock<() => void>;
    onSelectMultiple: Mock<(ids: string[]) => void>;
    onDeleteElements: Mock<(ids: string[]) => void>;
    selected: () => string | undefined;
  }

  /** Drives the real handler; selection state follows what the handler selects, like the real editor store. */
  function setup(
    initial: string | undefined,
    overrides: {
      isDesignMode?: () => boolean;
      getDocument?: () => Document | null;
      selectedItemIndices?: Record<string, number | null>;
      nodeMapLookup?: NodeMapLookup;
    } = {},
  ): Harness {
    let current: string | undefined = initial;
    const onSelectElement = mock((id: string, _itemIndex?: number | null) => {
      current = id;
    });
    const onClearSelection = mock(() => {
      current = undefined;
    });
    const onSelectMultiple = mock((_ids: string[]) => {});
    const onDeleteElements = mock((_ids: string[]) => {});

    const { handler, dispose } = createDesignKeydownHandler({
      getState: () => ({
        selectedIds: current ? [current] : [],
        selectedItemIndices: overrides.selectedItemIndices,
      }),
      getDocument: overrides.getDocument ?? (() => document),
      callbacks: { onSelectElement, onSelectMultiple, onClearSelection, onDeleteElements },
      isDesignMode: overrides.isDesignMode ?? (() => true),
      nodeMapLookup: overrides.nodeMapLookup ?? lookup,
    });
    return {
      handler,
      dispose,
      onSelectElement,
      onClearSelection,
      onSelectMultiple,
      onDeleteElements,
      selected: () => current,
    };
  }

  function expectNothingElseTouched(h: Harness): void {
    expect(h.onClearSelection).not.toHaveBeenCalled();
    expect(h.onSelectMultiple).not.toHaveBeenCalled();
    expect(h.onDeleteElements).not.toHaveBeenCalled();
  }

  it('Tab selects exactly the next sibling (not self, parent, child or cousin) and prevents default', () => {
    const h = setup(feed);
    const event = makeKeyEvent('Tab');

    expect(h.handler(event)).toBe(true);

    expect(event.defaultPrevented).toBe(true);
    expect(h.onSelectElement).toHaveBeenCalledTimes(1);
    expect(h.onSelectElement).toHaveBeenCalledWith(footer, undefined);
    expect(h.selected()).toBe(footer);
    expect(h.selected()).not.toBe(feed);
    expect([root, card, cousin, other]).not.toContain(h.selected());
    expectNothingElseTouched(h);
    h.dispose();
  });

  it('Shift+Tab selects exactly the previous sibling (not self, parent, child or cousin) and prevents default', () => {
    const h = setup(feed);
    const event = makeKeyEvent('Tab', { shiftKey: true });

    expect(h.handler(event)).toBe(true);

    expect(event.defaultPrevented).toBe(true);
    expect(h.onSelectElement).toHaveBeenCalledTimes(1);
    expect(h.onSelectElement).toHaveBeenCalledWith(header, undefined);
    expect(h.selected()).toBe(header);
    expect(h.selected()).not.toBe(feed);
    expect([root, card, cousin, other]).not.toContain(h.selected());
    expectNothingElseTouched(h);
    h.dispose();
  });

  it('Tab wraps from the last sibling to the first', () => {
    const h = setup(footer);
    const event = makeKeyEvent('Tab');

    expect(h.handler(event)).toBe(true);

    expect(event.defaultPrevented).toBe(true);
    expect(h.onSelectElement).toHaveBeenCalledTimes(1);
    expect(h.onSelectElement).toHaveBeenCalledWith(header, undefined);
    expect(h.selected()).toBe(header);
    h.dispose();
  });

  it('Shift+Tab wraps from the first sibling to the last', () => {
    const h = setup(header);
    const event = makeKeyEvent('Tab', { shiftKey: true });

    expect(h.handler(event)).toBe(true);

    expect(event.defaultPrevented).toBe(true);
    expect(h.onSelectElement).toHaveBeenCalledTimes(1);
    expect(h.onSelectElement).toHaveBeenCalledWith(footer, undefined);
    expect(h.selected()).toBe(footer);
    h.dispose();
  });

  it('repeated Tab visits every sibling once in order and changes the selection on each press', () => {
    const h = setup(header);
    const visited: string[] = [];

    for (let press = 0; press < 3; press++) {
      const before = h.selected();
      h.handler(makeKeyEvent('Tab'));
      expect(h.selected()).not.toBe(before);
      visited.push(h.selected() as string);
    }

    expect(visited).toEqual([feed, footer, header]);
    h.dispose();
  });

  it('only child: Tab and Shift+Tab hand the same element back to the select callback and prevent default', () => {
    const h = setup(loneChild);
    const tab = makeKeyEvent('Tab');
    const shiftTab = makeKeyEvent('Tab', { shiftKey: true });

    expect(h.handler(tab)).toBe(true);
    expect(h.handler(shiftTab)).toBe(true);

    expect(tab.defaultPrevented).toBe(true);
    expect(shiftTab.defaultPrevented).toBe(true);
    expect(h.onSelectElement).toHaveBeenCalledTimes(2);
    expect(h.onSelectElement).toHaveBeenNthCalledWith(1, loneChild, undefined);
    expect(h.onSelectElement).toHaveBeenNthCalledWith(2, loneChild, undefined);
    expect(h.selected()).toBe(loneChild);
    expectNothingElseTouched(h);
    h.dispose();
  });

  it('with no selection Tab and Shift+Tab call nothing and are left to the browser', () => {
    const h = setup(undefined);
    const tab = makeKeyEvent('Tab');
    const shiftTab = makeKeyEvent('Tab', { shiftKey: true });

    expect(h.handler(tab)).toBe(false);
    expect(h.handler(shiftTab)).toBe(false);

    expect(tab.defaultPrevented).toBe(false);
    expect(shiftTab.defaultPrevented).toBe(false);
    expect(h.onSelectElement).not.toHaveBeenCalled();
    expectNothingElseTouched(h);
    h.dispose();
  });

  it('root element (no parent): Tab is consumed and prevented but selects nothing', () => {
    const h = setup(root);
    const event = makeKeyEvent('Tab');

    expect(h.handler(event)).toBe(true);

    expect(event.defaultPrevented).toBe(true);
    expect(h.onSelectElement).not.toHaveBeenCalled();
    expect(h.selected()).toBe(root);
    expectNothingElseTouched(h);
    h.dispose();
  });

  it('selected ref missing from the node map: Tab is consumed and prevented but selects nothing', () => {
    const h = setup('Ghost.tsx:9:9');
    const event = makeKeyEvent('Tab');

    expect(h.handler(event)).toBe(true);

    expect(event.defaultPrevented).toBe(true);
    expect(h.onSelectElement).not.toHaveBeenCalled();
    h.dispose();
  });

  it('navigates from the first selected id when several are selected', () => {
    const onSelectElement = mock((_id: string, _itemIndex?: number | null) => {});
    const { handler, dispose } = createDesignKeydownHandler({
      getState: () => ({ selectedIds: [header, footer] }),
      getDocument: () => document,
      callbacks: {
        onSelectElement,
        onSelectMultiple: mock(() => {}),
        onClearSelection: mock(() => {}),
        onDeleteElements: mock(() => {}),
      },
      isDesignMode: () => true,
      nodeMapLookup: lookup,
    });

    handler(makeKeyEvent('Tab'));

    expect(onSelectElement).toHaveBeenCalledTimes(1);
    expect(onSelectElement).toHaveBeenCalledWith(feed, undefined);
    dispose();
  });

  it('keeps the selected .map() row: Tab and Shift+Tab pass the selected element row index to the select callback', () => {
    const forward = setup(header, { selectedItemIndices: { [header]: 3 } });
    forward.handler(makeKeyEvent('Tab'));
    expect(forward.onSelectElement).toHaveBeenCalledTimes(1);
    expect(forward.onSelectElement).toHaveBeenCalledWith(feed, 3);
    forward.dispose();

    const backward = setup(feed, { selectedItemIndices: { [feed]: 0 } });
    backward.handler(makeKeyEvent('Tab', { shiftKey: true }));
    expect(backward.onSelectElement).toHaveBeenCalledTimes(1);
    expect(backward.onSelectElement).toHaveBeenCalledWith(header, 0);
    backward.dispose();
  });

  it('keeps the row for Shift+Tab between two repeated siblings', () => {
    const h = setup(feed, { selectedItemIndices: { [feed]: 3 } });

    h.handler(makeKeyEvent('Tab', { shiftKey: true }));

    expect(h.onSelectElement).toHaveBeenCalledWith(header, 3);
    h.dispose();
  });

  it('drops the row index for a static sibling even though the lookup falls back to the first occurrence', () => {
    const h = setup(header, { selectedItemIndices: { [header]: 3 } });

    h.handler(makeKeyEvent('Tab', { shiftKey: true }));

    expect(h.onSelectElement).toHaveBeenCalledTimes(1);
    expect(h.onSelectElement).toHaveBeenCalledWith(footer, undefined);
    h.dispose();
  });

  it('never borrows another row occurrence for a conditional sibling: unprovable rows get no index', () => {
    // Four rows each render <a/>; <b/> is omitted in row 1, so b's occurrence list is rows [0, 2, 3].
    const parent = 'Cond.tsx:1:0';
    const a = 'Cond.tsx:2:2';
    const b = 'Cond.tsx:3:2';
    const condRoot = document.createElement('div');
    const condRows = Array.from({ length: 4 }, (_, rowIndex) => {
      const container = condRoot.appendChild(document.createElement('div'));
      const elA = container.appendChild(document.createElement('div'));
      const elB = rowIndex === 1 ? null : container.appendChild(document.createElement('div'));
      return { elA, elB };
    });
    const condLookup = domLookup(
      createLookup([
        makeEntry({ nodeRef: parent, children: [a, b] }),
        makeEntry({ nodeRef: a, parentRef: parent, loc: at(2) }),
        makeEntry({ nodeRef: b, parentRef: parent, loc: at(3) }),
      ]),
      {
        2: condRows.map((row) => row.elA),
        3: condRows.flatMap((row) => (row.elB ? [row.elB] : [])),
      },
    );

    // a has 4 occurrences, b has 3: rows cannot be matched by ordinal, so no index is passed
    // (not b occurrence 2, which would be row 3's <b/>).
    for (const row of [2, 1]) {
      const h = setup(a, { selectedItemIndices: { [a]: row }, nodeMapLookup: condLookup });
      h.handler(makeKeyEvent('Tab'));
      expect(h.onSelectElement).toHaveBeenCalledTimes(1);
      expect(h.onSelectElement).toHaveBeenCalledWith(b, undefined);
      h.dispose();
    }
  });

  it('omits the index when another occurrence lies between the selected element and its nearest sibling', () => {
    // fragment rows [A], [A, B], [B]: A0 A1 B0 B1 under one parent; row 0 renders no <b/>
    const parent = 'Gap.tsx:1:0';
    const a = 'Gap.tsx:2:2';
    const b = 'Gap.tsx:3:2';
    const list = document.createElement('div');
    const a0 = list.appendChild(document.createElement('div'));
    const a1 = list.appendChild(document.createElement('div'));
    const b0 = list.appendChild(document.createElement('div'));
    const b1 = list.appendChild(document.createElement('div'));
    const gapLookup = domLookup(
      createLookup([
        makeEntry({ nodeRef: parent, children: [a, b] }),
        makeEntry({ nodeRef: a, parentRef: parent, loc: at(2) }),
        makeEntry({ nodeRef: b, parentRef: parent, loc: at(3) }),
      ]),
      { 2: [a0, a1], 3: [b0, b1] },
    );

    const h = setup(a, { selectedItemIndices: { [a]: 0 }, nodeMapLookup: gapLookup });
    h.handler(makeKeyEvent('Tab'));

    expect(h.onSelectElement).toHaveBeenCalledWith(b, undefined);
    h.dispose();
  });

  it('tells fragment rows apart when every row shares one DOM parent', () => {
    // items.map(() => <><h2/><p/></>): h2 p h2 p h2 p ... directly under one parent
    const parent = 'Frag.tsx:1:0';
    const h2 = 'Frag.tsx:2:2';
    const p = 'Frag.tsx:3:2';
    const list = document.createElement('div');
    const h2s: HTMLElement[] = [];
    const ps: HTMLElement[] = [];
    for (let i = 0; i < 4; i++) {
      h2s.push(list.appendChild(document.createElement('h2')));
      ps.push(list.appendChild(document.createElement('p')));
    }
    const fragLookup = domLookup(
      createLookup([
        makeEntry({ nodeRef: parent, children: [h2, p] }),
        makeEntry({ nodeRef: h2, parentRef: parent, loc: at(2) }),
        makeEntry({ nodeRef: p, parentRef: parent, loc: at(3) }),
      ]),
      { 2: h2s, 3: ps },
    );

    const forward = setup(h2, { selectedItemIndices: { [h2]: 3 }, nodeMapLookup: fragLookup });
    forward.handler(makeKeyEvent('Tab'));
    expect(forward.onSelectElement).toHaveBeenCalledWith(p, 3);
    forward.dispose();

    const backward = setup(h2, { selectedItemIndices: { [h2]: 2 }, nodeMapLookup: fragLookup });
    backward.handler(makeKeyEvent('Tab', { shiftKey: true }));
    expect(backward.onSelectElement).toHaveBeenCalledWith(p, 2);
    backward.dispose();
  });

  it('keeps the selected occurrence when the only child navigates to itself', () => {
    const parent = 'List.tsx:1:0';
    const li = 'List.tsx:2:2';
    const ul = document.createElement('ul');
    const items = Array.from({ length: 5 }, () => ul.appendChild(document.createElement('li')));
    const listLookup = domLookup(
      createLookup([
        makeEntry({ nodeRef: parent, children: [li] }),
        makeEntry({ nodeRef: li, parentRef: parent, loc: at(2) }),
      ]),
      { 2: items },
    );

    const h = setup(li, { selectedItemIndices: { [li]: 3 }, nodeMapLookup: listLookup });
    h.handler(makeKeyEvent('Tab'));

    expect(h.onSelectElement).toHaveBeenCalledWith(li, 3);
    h.dispose();
  });

  it('terminates when the extension reports duplicate sibling refs from conditional fragment rows', () => {
    // fragment rows [A,B], [B], [A] make the parent's children [A, B, B, A]
    const parent = 'Dup.tsx:1:0';
    const a = 'Dup.tsx:2:2';
    const b = 'Dup.tsx:3:2';
    const list = document.createElement('div');
    const a0 = list.appendChild(document.createElement('div'));
    const b0 = list.appendChild(document.createElement('div'));
    const b1 = list.appendChild(document.createElement('div'));
    const a1 = list.appendChild(document.createElement('div'));
    const dupLookup = domLookup(
      createLookup([
        makeEntry({ nodeRef: parent, children: [a, b, b, a] }),
        makeEntry({ nodeRef: a, parentRef: parent, loc: at(2) }),
        makeEntry({ nodeRef: b, parentRef: parent, loc: at(3) }),
      ]),
      { 2: [a0, a1], 3: [b0, b1] },
    );

    const h = setup(a, { selectedItemIndices: { [a]: 1 }, nodeMapLookup: dupLookup });
    h.handler(makeKeyEvent('Tab'));

    expect(h.onSelectElement).toHaveBeenCalledTimes(1);
    h.dispose();
  });

  it('leaves Ctrl, Meta and Alt + Tab unconsumed so the host can handle them', () => {
    for (const mod of ['ctrlKey', 'metaKey', 'altKey'] as const) {
      const h = setup(feed);
      const event = makeKeyEvent('Tab', { [mod]: true });

      expect(h.handler(event)).toBe(false);

      expect(event.defaultPrevented).toBe(false);
      expect(h.onSelectElement).not.toHaveBeenCalled();
      h.dispose();
    }
  });

  it('passes no row index when the selected element has no row entry (index only for the selected id)', () => {
    const h = setup(feed, { selectedItemIndices: { [header]: 5 } });

    h.handler(makeKeyEvent('Tab'));

    expect(h.onSelectElement).toHaveBeenCalledTimes(1);
    expect(h.onSelectElement).toHaveBeenCalledWith(footer, undefined);
    h.dispose();
  });

  it('forwards an explicit null row index unchanged', () => {
    const h = setup(feed, { selectedItemIndices: { [feed]: null } });

    h.handler(makeKeyEvent('Tab'));

    expect(h.onSelectElement).toHaveBeenCalledWith(footer, null);
    h.dispose();
  });

  it('does not act when design mode is off', () => {
    const h = setup(feed, { isDesignMode: () => false });
    const event = makeKeyEvent('Tab');

    expect(h.handler(event)).toBe(false);

    expect(event.defaultPrevented).toBe(false);
    expect(h.onSelectElement).not.toHaveBeenCalled();
    h.dispose();
  });

  it('does not act when there is no document', () => {
    const h = setup(feed, { getDocument: () => null });
    const event = makeKeyEvent('Tab');

    expect(h.handler(event)).toBe(false);

    expect(event.defaultPrevented).toBe(false);
    expect(h.onSelectElement).not.toHaveBeenCalled();
    h.dispose();
  });

  it('keeps Tab for focus movement while typing in an input, textarea, select or contenteditable', () => {
    for (const tag of ['input', 'textarea', 'select', 'div'] as const) {
      const h = setup(feed);
      const field = document.createElement(tag);
      if (tag === 'div') field.setAttribute('contenteditable', 'true');
      document.body.appendChild(field);
      const event = makeKeyEvent('Tab');
      field.dispatchEvent(event);

      expect(event.target).toBe(field);
      expect(h.handler(event)).toBe(false);

      expect(event.defaultPrevented).toBe(false);
      expect(h.onSelectElement).not.toHaveBeenCalled();
      field.remove();
      h.dispose();
    }
  });
});
