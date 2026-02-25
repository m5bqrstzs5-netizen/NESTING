#!/usr/bin/env python3
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

DASH_TOKENS = ("CENTER", "HIDDEN", "DASH", "PHANTOM", "DOT")


@dataclass(frozen=True)
class Config:
    eps: float = 3.0
    dy: float = 6.0
    marker_max_height: float = 10.0
    marker_max_stroke: float = 25.0
    delete_dashed: bool = False
    recursive: bool = False
    keep_subdirs: bool = True


@dataclass
class BBox:
    minx: float
    miny: float
    maxx: float
    maxy: float

    def intersects(self, other: "BBox") -> bool:
        return not (self.maxx < other.minx or self.minx > other.maxx or self.maxy < other.miny or self.miny > other.maxy)

    @property
    def height(self) -> float:
        return self.maxy - self.miny

    def expand(self, eps: float, dy: float) -> "BBox":
        return BBox(self.minx - eps, self.miny - dy, self.maxx + eps, self.maxy + dy)


@dataclass
class Entity:
    start: int
    end: int
    etype: str


@dataclass
class ProcessResult:
    source: Path
    target: Path
    anchors_found: int
    moved_to_mark: int
    removed_anchors: int


def _num(v: Optional[str], default: float = 0.0) -> float:
    try:
        return float(v) if v is not None else default
    except ValueError:
        return default


def _entity_pairs(pairs: List[List[str]], ent: Entity) -> List[List[str]]:
    return pairs[ent.start:ent.end]


def _first_code(ent_pairs: List[List[str]], code: str) -> Optional[str]:
    for c, v in ent_pairs:
        if c == code:
            return v
    return None


def _all_code(ent_pairs: List[List[str]], code: str) -> List[str]:
    return [v for c, v in ent_pairs if c == code]


def _set_layer(pairs: List[List[str]], ent: Entity, layer: str) -> None:
    for i in range(ent.start, ent.end):
        if pairs[i][0] == "8":
            pairs[i][1] = layer
            return
    pairs.insert(ent.start + 1, ["8", layer])
    ent.end += 1


def _read_pairs(path: Path) -> List[List[str]]:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    if len(lines) % 2 != 0:
        lines.append("")
    return [[lines[i].strip(), lines[i + 1].rstrip("\n")] for i in range(0, len(lines), 2)]


def _write_pairs(path: Path, pairs: List[List[str]]) -> None:
    out = []
    for c, v in pairs:
        out.append(str(c))
        out.append(str(v))
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def _section_span(pairs: List[List[str]], name: str) -> Optional[Tuple[int, int]]:
    i = 0
    while i < len(pairs) - 1:
        if pairs[i][0] == "0" and pairs[i][1] == "SECTION" and i + 1 < len(pairs) and pairs[i + 1] == ["2", name]:
            j = i + 2
            while j < len(pairs):
                if pairs[j][0] == "0" and pairs[j][1] == "ENDSEC":
                    return i, j
                j += 1
            return None
        i += 1
    return None


def _parse_entities_in_span(pairs: List[List[str]], start: int, end: int) -> List[Entity]:
    entities: List[Entity] = []
    i = start
    while i < end:
        if pairs[i][0] == "0":
            et = pairs[i][1]
            j = i + 1
            while j < end and pairs[j][0] != "0":
                j += 1
            entities.append(Entity(i, j, et))
            i = j
        else:
            i += 1
    return entities


def _line_bbox(ent_pairs: List[List[str]]) -> Optional[BBox]:
    x1, y1 = _num(_first_code(ent_pairs, "10")), _num(_first_code(ent_pairs, "20"))
    x2, y2 = _num(_first_code(ent_pairs, "11")), _num(_first_code(ent_pairs, "21"))
    return BBox(min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))


def _line_length(ent_pairs: List[List[str]]) -> float:
    x1, y1 = _num(_first_code(ent_pairs, "10")), _num(_first_code(ent_pairs, "20"))
    x2, y2 = _num(_first_code(ent_pairs, "11")), _num(_first_code(ent_pairs, "21"))
    return math.hypot(x2 - x1, y2 - y1)


def _lwpoly_points(ent_pairs: List[List[str]]) -> List[Tuple[float, float]]:
    xs = _all_code(ent_pairs, "10")
    ys = _all_code(ent_pairs, "20")
    return [(_num(x), _num(y)) for x, y in zip(xs, ys)]


def _poly_bbox(points: List[Tuple[float, float]]) -> Optional[BBox]:
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return BBox(min(xs), min(ys), max(xs), max(ys))


def _entity_bbox(ent: Entity, ent_pairs: List[List[str]], block_bboxes: Dict[str, BBox]) -> Optional[BBox]:
    t = ent.etype
    if t == "LINE":
        return _line_bbox(ent_pairs)
    if t in {"TEXT", "MTEXT"}:
        x, y = _num(_first_code(ent_pairs, "10")), _num(_first_code(ent_pairs, "20"))
        h = max(_num(_first_code(ent_pairs, "40"), 1.0), 0.1)
        return BBox(x, y, x + h * 2.0, y + h)
    if t == "CIRCLE":
        x, y, r = _num(_first_code(ent_pairs, "10")), _num(_first_code(ent_pairs, "20")), abs(_num(_first_code(ent_pairs, "40")))
        return BBox(x - r, y - r, x + r, y + r)
    if t == "ARC":
        x, y, r = _num(_first_code(ent_pairs, "10")), _num(_first_code(ent_pairs, "20")), abs(_num(_first_code(ent_pairs, "40")))
        return BBox(x - r, y - r, x + r, y + r)
    if t == "LWPOLYLINE":
        return _poly_bbox(_lwpoly_points(ent_pairs))
    if t == "INSERT":
        name = (_first_code(ent_pairs, "2") or "").upper()
        bb = block_bboxes.get(name)
        if not bb:
            return None
        ix, iy = _num(_first_code(ent_pairs, "10")), _num(_first_code(ent_pairs, "20"))
        sx = _num(_first_code(ent_pairs, "41"), 1.0)
        sy = _num(_first_code(ent_pairs, "42"), 1.0)
        return BBox(ix + bb.minx * sx, iy + bb.miny * sy, ix + bb.maxx * sx, iy + bb.maxy * sy)
    return None


def _is_dashed_by_linetype(ent_pairs: List[List[str]]) -> bool:
    lt = (_first_code(ent_pairs, "6") or "").upper()
    return bool(lt) and lt != "CONTINUOUS" and any(t in lt for t in DASH_TOKENS)


def _is_closed(ent: Entity, ent_pairs: List[List[str]]) -> bool:
    if ent.etype in {"CIRCLE", "ELLIPSE", "HATCH", "SPLINE", "SOLID", "TRACE"}:
        return True
    if ent.etype == "LWPOLYLINE":
        flag = int(_num(_first_code(ent_pairs, "70"), 0))
        return bool(flag & 1)
    return False


def _line_is_horizontal_short(ent_pairs: List[List[str]], max_len: float) -> bool:
    b = _line_bbox(ent_pairs)
    if not b:
        return False
    length = _line_length(ent_pairs)
    dx = b.maxx - b.minx
    dy = b.maxy - b.miny
    return dx > 0 and dy <= max(0.2, 0.05 * dx) and length <= max_len


def _detect_dash_geometry(entities: List[Entity], pairs: List[List[str]], block_bboxes: Dict[str, BBox], cfg: Config) -> List[int]:
    short_lines: List[Tuple[int, BBox]] = []
    for idx, ent in enumerate(entities):
        if ent.etype != "LINE":
            continue
        ep = _entity_pairs(pairs, ent)
        if _line_is_horizontal_short(ep, cfg.marker_max_stroke):
            bb = _entity_bbox(ent, ep, block_bboxes)
            if bb:
                short_lines.append((idx, bb))
    if len(short_lines) < 3:
        return []

    short_lines.sort(key=lambda x: (x[1].miny + x[1].maxy) / 2)
    clusters: List[List[Tuple[int, BBox]]] = []
    for item in short_lines:
        cy = (item[1].miny + item[1].maxy) / 2
        placed = False
        for cl in clusters:
            c0 = (cl[0][1].miny + cl[0][1].maxy) / 2
            if abs(cy - c0) <= max(1.0, cfg.dy / 4):
                cl.append(item)
                placed = True
                break
        if not placed:
            clusters.append([item])

    anchors: List[int] = []
    for cl in clusters:
        if len(cl) < 3:
            continue
        sorted_cl = sorted(cl, key=lambda x: x[1].minx)
        gaps = 0
        for i in range(1, len(sorted_cl)):
            if sorted_cl[i][1].minx > sorted_cl[i - 1][1].maxx + 0.01:
                gaps += 1
        if gaps >= 2:
            anchors.append(sorted_cl[0][0])
    return anchors


def _build_blocks(pairs: List[List[str]]) -> Dict[str, List[Entity]]:
    span = _section_span(pairs, "BLOCKS")
    if not span:
        return {}
    start, end = span
    ents = _parse_entities_in_span(pairs, start + 2, end)
    blocks: Dict[str, List[Entity]] = {}
    current_name = None
    current: List[Entity] = []
    for e in ents:
        ep = _entity_pairs(pairs, e)
        if e.etype == "BLOCK":
            current_name = (_first_code(ep, "2") or "").upper()
            current = []
        elif e.etype == "ENDBLK":
            if current_name:
                blocks[current_name] = current[:]
            current_name = None
            current = []
        elif current_name:
            current.append(e)
    return blocks


def _block_bboxes(blocks: Dict[str, List[Entity]], pairs: List[List[str]]) -> Dict[str, BBox]:
    out: Dict[str, BBox] = {}
    for name, ents in blocks.items():
        boxes = []
        for e in ents:
            bb = _entity_bbox(e, _entity_pairs(pairs, e), out)
            if bb:
                boxes.append(bb)
        if boxes:
            out[name] = BBox(min(b.minx for b in boxes), min(b.miny for b in boxes), max(b.maxx for b in boxes), max(b.maxy for b in boxes))
    return out


def _line_like_len(ent: Entity, ep: List[List[str]]) -> Optional[float]:
    if ent.etype == "LINE":
        return _line_length(ep)
    if ent.etype == "ARC":
        r = abs(_num(_first_code(ep, "40")))
        a0 = _num(_first_code(ep, "50"))
        a1 = _num(_first_code(ep, "51"))
        return math.radians(abs(a1 - a0)) * r
    if ent.etype == "LWPOLYLINE":
        pts = _lwpoly_points(ep)
        if len(pts) < 2:
            return 0.0
        return sum(math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]) for i in range(1, len(pts)))
    return None


def _insert_marker_candidate(ent_pairs: List[List[str]], zone: BBox, cfg: Config, blocks: Dict[str, List[Entity]], pairs: List[List[str]], block_bboxes: Dict[str, BBox]) -> bool:
    name = (_first_code(ent_pairs, "2") or "").upper()
    bb = block_bboxes.get(name)
    if not bb:
        return False
    ix, iy = _num(_first_code(ent_pairs, "10")), _num(_first_code(ent_pairs, "20"))
    sx = _num(_first_code(ent_pairs, "41"), 1.0)
    sy = _num(_first_code(ent_pairs, "42"), 1.0)
    ibox = BBox(ix + bb.minx * sx, iy + bb.miny * sy, ix + bb.maxx * sx, iy + bb.maxy * sy)
    if not ibox.intersects(zone) or ibox.height > cfg.marker_max_height:
        return False

    ents = blocks.get(name, [])
    short_strokes = 0
    for e in ents:
        ep = _entity_pairs(pairs, e)
        if _is_closed(e, ep):
            return False
        if e.etype in {"TEXT", "MTEXT"}:
            return True
        ll = _line_like_len(e, ep)
        if ll is None:
            continue
        if ll <= cfg.marker_max_stroke:
            short_strokes += 1
        else:
            return False
    return short_strokes >= 2


def _is_marker_candidate(ent: Entity, ep: List[List[str]], zone: BBox, cfg: Config, blocks: Dict[str, List[Entity]], pairs: List[List[str]], block_bboxes: Dict[str, BBox]) -> bool:
    bb = _entity_bbox(ent, ep, block_bboxes)
    if not bb or not bb.intersects(zone):
        return False
    if bb.height > cfg.marker_max_height:
        return False

    if ent.etype == "INSERT":
        return _insert_marker_candidate(ep, zone, cfg, blocks, pairs, block_bboxes)

    if _is_closed(ent, ep):
        return False
    if ent.etype in {"TEXT", "MTEXT"}:
        return True

    ll = _line_like_len(ent, ep)
    return ll is not None and ll <= cfg.marker_max_stroke


def _iter_targets(paths: Sequence[Path], recursive: bool) -> Iterator[Path]:
    for path in paths:
        if path.is_file() and path.suffix.lower() == ".dxf":
            yield path
        elif path.is_dir():
            pat = "**/*.dxf" if recursive else "*.dxf"
            for f in path.glob(pat):
                if f.is_file():
                    yield f


def _output_path(src: Path, out_dir: Path, base: Optional[Path], keep_subdirs: bool) -> Path:
    if keep_subdirs and base:
        return out_dir / src.relative_to(base)
    return out_dir / src.name


def process_file(src: Path, dst: Path, cfg: Config) -> ProcessResult:
    pairs = _read_pairs(src)
    ent_span = _section_span(pairs, "ENTITIES")
    if not ent_span:
        raise ValueError("DXF has no ENTITIES section")

    blocks = _build_blocks(pairs)
    block_boxes = _block_bboxes(blocks, pairs)

    start, end = ent_span
    entities = _parse_entities_in_span(pairs, start + 2, end)

    for ent in entities:
        _set_layer(pairs, ent, "CUT")

    anchors: List[int] = []
    for i, ent in enumerate(entities):
        ep = _entity_pairs(pairs, ent)
        if _is_dashed_by_linetype(ep):
            anchors.append(i)
    anchors.extend(_detect_dash_geometry(entities, pairs, block_boxes, cfg))
    anchors = sorted(set(anchors))

    mark_idxs: set[int] = set()
    for aidx in anchors:
        abb = _entity_bbox(entities[aidx], _entity_pairs(pairs, entities[aidx]), block_boxes)
        if not abb:
            continue
        zone = abb.expand(cfg.eps, cfg.dy)
        for i, ent in enumerate(entities):
            if i == aidx:
                continue
            ep = _entity_pairs(pairs, ent)
            if _is_marker_candidate(ent, ep, zone, cfg, blocks, pairs, block_boxes):
                mark_idxs.add(i)

    for i in mark_idxs:
        _set_layer(pairs, entities[i], "MARK")

    removed = 0
    if cfg.delete_dashed and mark_idxs:
        for aidx in sorted(anchors, reverse=True):
            ent = entities[aidx]
            del pairs[ent.start:ent.end]
            removed += 1

    dst.parent.mkdir(parents=True, exist_ok=True)
    _write_pairs(dst, pairs)
    return ProcessResult(src, dst, len(anchors), len(mark_idxs), removed)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Laser Bot: move only marker entities to MARK layer")
    p.add_argument("inputs", nargs="+", help="DXF files or folders")
    p.add_argument("-o", "--output", required=True, help="Output folder")
    p.add_argument("--recursive", action="store_true", help="Process folders recursively")
    p.add_argument("--no-keep-subdirs", action="store_true", help="Do not preserve input subfolder structure")
    p.add_argument("--eps", type=float, default=3.0)
    p.add_argument("--dy", type=float, default=6.0)
    p.add_argument("--marker-max-height", type=float, default=10.0)
    p.add_argument("--marker-max-stroke", type=float, default=25.0)
    p.add_argument("--delete-dashed", action="store_true")
    return p.parse_args()


def main() -> int:
    args = parse_args()
    cfg = Config(
        eps=args.eps,
        dy=args.dy,
        marker_max_height=args.marker_max_height,
        marker_max_stroke=args.marker_max_stroke,
        delete_dashed=args.delete_dashed,
        recursive=args.recursive,
        keep_subdirs=not args.no_keep_subdirs,
    )
    inputs = [Path(x).resolve() for x in args.inputs]
    out_dir = Path(args.output).resolve()
    files = sorted(set(_iter_targets(inputs, cfg.recursive)))
    if not files:
        print("No DXF files found")
        return 1

    ok = 0
    for src in files:
        base = next((i for i in inputs if i.is_dir() and src.is_relative_to(i)), None)
        dst = _output_path(src, out_dir, base, cfg.keep_subdirs)
        try:
            res = process_file(src, dst, cfg)
            ok += 1
            print(f"OK {src.name}: anchors={res.anchors_found} mark={res.moved_to_mark} removed={res.removed_anchors}")
        except Exception as e:
            print(f"ERROR {src}: {e}")
    print(f"Done {ok}/{len(files)}")
    return 0 if ok == len(files) else 2


if __name__ == "__main__":
    raise SystemExit(main())
