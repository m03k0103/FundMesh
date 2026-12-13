import { describe, expect, it } from 'vitest';
import { MultiDirectedGraph } from 'graphology';
import { GraphSourceManager, selectIntersectingTiles } from '../tileManager';
import type { GraphEdgeRow, GraphNodeRow, TileIndexManifest } from '../../types/graph';

function makeNode(node_id: string, x = 0, y = 0, node_type: GraphNodeRow['node_type'] = 'corp'): GraphNodeRow {
  return {
    fiscal_year: 'R7',
    node_id,
    node_type,
    label: node_id,
    party_name: '',
    color: '#F59E0B',
    x,
    y,
    size: 8,
    total_in: 100,
    total_out: 0,
    total_volume: 100,
    lod_tier: 2,
    org_category: '',
    prefecture: '東京都',
    occupation: '',
    diet_member_id: '',
    house: '',
    source_pdf_name: '',
    source_pdf_url: '',
    report_uid: 10,
  };
}

function makeEdge(edge_id: string, source_id: string, target_id: string): GraphEdgeRow {
  return {
    fiscal_year: 'R7',
    edge_id,
    source_id,
    target_id,
    edge_type: 'income',
    amount: 100_000,
    tx_count: 1,
    lod_tier: 2,
    category: '寄附',
    source_pdf_name: '',
    source_pdf_url: '',
    report_uid: 10,
  };
}

describe('GraphSourceManager and selectIntersectingTiles', () => {
  it('selects tiles matching zoom ratio thresholds and expanded viewport bounds', () => {
    const index: TileIndexManifest = {
      fiscal_year: 'R7',
      bounds: { min_x: -1000, max_x: 1000, min_y: -1000, max_y: 1000 },
      levels: [
        {
          z: 1,
          lod: 2,
          cols: 2,
          rows: 2,
          max_ratio: 0.55,
          tiles: [
            { key: '1:0_0', tx: 0, ty: 0, min_x: -1000, max_x: 0, min_y: -1000, max_y: 0, files: ['a.json'], node_count: 1, edge_count: 0 },
            { key: '1:1_1', tx: 1, ty: 1, min_x: 0, max_x: 1000, min_y: 0, max_y: 1000, files: ['b.json'], node_count: 1, edge_count: 0 },
          ],
        },
        {
          z: 2,
          lod: 3,
          cols: 4,
          rows: 4,
          max_ratio: 0.18,
          tiles: [
            { key: '2:0_0', tx: 0, ty: 0, min_x: -1000, max_x: -500, min_y: -1000, max_y: -500, files: ['c.json'], node_count: 1, edge_count: 0 },
          ],
        },
      ],
    };

    expect(selectIntersectingTiles(index, { minX: -900, maxX: 900, minY: -900, maxY: 900, ratio: 1.0 })).toEqual([]);
    expect(
      selectIntersectingTiles(index, { minX: -900, maxX: -200, minY: -900, maxY: -200, ratio: 0.4 }).map((t) => t.key)
    ).toEqual(['1:0_0']);
    expect(
      selectIntersectingTiles(index, { minX: -900, maxX: -600, minY: -900, maxY: -600, ratio: 0.12 }).map((t) => t.key)
    ).toEqual(['1:0_0', '2:0_0']);
  });

  it('preserves shared overview/selected nodes when out-of-viewport tiles unmount', () => {
    const g = new MultiDirectedGraph();
    const mgr = new GraphSourceManager(g);

    const org = makeNode('D000000000001', 0, 0, 'organization');
    const sharedAnchor = makeNode('U000000000002', -200, -100, 'corp');
    const tileOnlyNode = makeNode('P000000000003', -400, -300, 'individual');
    const eShared = makeEdge('e1', 'U000000000002', 'D000000000001');
    const eTileOnly = makeEdge('e2', 'P000000000003', 'D000000000001');

    mgr.mountSource('overview', [org], [], 'dark');
    mgr.mountSource('tile:1:0_0', [sharedAnchor, tileOnlyNode], [eShared, eTileOnly], 'dark');
    mgr.mountSource('tile:1:0_1', [sharedAnchor], [eShared], 'dark');
    mgr.mountSource('selected', [tileOnlyNode], [], 'dark');

    expect(g.order).toBe(3);
    expect(g.size).toBe(2);

    // Unmount tile:1:0_0 -> sharedAnchor kept (tile:1:0_1), org kept (overview), tileOnlyNode kept (selected),
    // while eTileOnly (only in tile:1:0_0) is dropped cleanly.
    mgr.unmountSource('tile:1:0_0');
    expect(g.hasNode('D000000000001')).toBe(true);
    expect(g.hasNode('U000000000002')).toBe(true);
    expect(g.hasNode('P000000000003')).toBe(true);
    expect(g.hasEdge('e1')).toBe(true);
    expect(g.hasEdge('e2')).toBe(false);

    // Unmount remaining tile & selected -> overview org still survives
    mgr.unmountSource('tile:1:0_1');
    mgr.unmountSource('selected');
    expect(g.hasNode('D000000000001')).toBe(true);
    expect(g.hasNode('U000000000002')).toBe(false);
    expect(g.hasNode('P000000000003')).toBe(false);
    expect(g.size).toBe(0);
  });

  it('prioritizes center-closest tiles and enforces maxActiveTileNodes budget', () => {
    const index: TileIndexManifest = {
      fiscal_year: 'R7',
      bounds: { min_x: -1000, max_x: 1000, min_y: -1000, max_y: 1000 },
      levels: [
        {
          z: 1,
          lod: 2,
          cols: 3,
          rows: 1,
          max_ratio: 0.28,
          tiles: [
            { key: '1:0_0', tx: 0, ty: 0, min_x: -1000, max_x: -300, min_y: -500, max_y: 500, files: ['left.json'], node_count: 15_000, edge_count: 0 },
            { key: '1:1_0', tx: 1, ty: 0, min_x: -300, max_x: 300, min_y: -500, max_y: 500, files: ['mid.json'], node_count: 20_000, edge_count: 0 },
            { key: '1:2_0', tx: 2, ty: 0, min_x: 300, max_x: 1000, min_y: -500, max_y: 500, files: ['right.json'], node_count: 20_000, edge_count: 0 },
          ],
        },
      ],
    };

    const picked = selectIntersectingTiles(
      index,
      { minX: -900, maxX: 900, minY: -400, maxY: 400, ratio: 0.25 },
      0.05,
      35_000
    );
    expect(picked.map((t) => t.key)).toEqual(['1:1_0', '1:0_0']);
  });

  it('silences per-node/edge graph events during mountSource/unmountSource and restores emit', () => {
    const g = new MultiDirectedGraph();
    const mgr = new GraphSourceManager(g);
    let eventCount = 0;
    g.on('nodeAdded', () => {
      eventCount += 1;
    });
    g.on('nodeDropped', () => {
      eventCount += 1;
    });
    g.on('edgeAdded', () => {
      eventCount += 1;
    });

    const n1 = makeNode('D000000000010', 0, 0, 'organization');
    const n2 = makeNode('U000000000011', 100, 0, 'corp');
    const e1 = makeEdge('e10', 'U000000000011', 'D000000000010');

    mgr.mountSource('tile:1:0_0', [n1, n2], [e1], 'dark');
    expect(g.order).toBe(2);
    expect(g.size).toBe(1);
    expect(eventCount).toBe(0);

    mgr.unmountSource('tile:1:0_0');
    expect(g.order).toBe(0);
    expect(eventCount).toBe(0);

    // Confirm graph.emit was restored after runSilenced
    g.addNode('direct', { label: 'direct', x: 0, y: 0, size: 5, color: '#fff' });
    expect(eventCount).toBe(1);
  });
});
