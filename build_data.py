"""Build data.js for the Cold Weather / LVO mind map.

Inputs (all in ./src):
  A_..G_*.json   extraction files: [{phase, topic, lvo, text, ref, file, line, note}]
  hub.json       {eyebrow, intro, thesis, flow, foot}            (hand-written)
  timeline.json  [{ph} | {t, r, id, lvo, ac}]                    (hand-written, optional)
  probes.json    [{q, a, r, lvo}]                                (hand-written, optional)
Output: ./data.js   (const CW = {...})

Run:  python build_data.py      then bump CACHE in sw.js.
"""
import datetime, glob, html, json, os, re, sys
from collections import OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")

NC = ["NC" + c for c in "ABCDEFHIJKLMNO"]
TN = ["TN" + c for c in "ABCDEFGHIJKLMNO"]
TR = ["TR" + c for c in "OPSTUV"]
FLEET = NC + TN + TR
FLEET_SET = set(FLEET)

BRANCHES = [  # key, title, phases, options
    ("defs", "Definitions, concepts and policy", ["policy"], {"lvo": False}),
    ("lvopol", "LVO policy, definitions and minima", ["policy"], {"lvo": True}),
    ("crew", "Crew qualification, recency and training", ["qualification", "training"], {}),
    ("plan", "Planning and dispatch: weather, runway state, limits, MEL", ["planning"], {}),
    ("pre", "Exterior inspection and cockpit preparation", ["preflight"], {}),
    ("deice", "De-icing / anti-icing and holdover time", ["deice"], {}),
    ("start", "Engine start and after start", ["start"], {}),
    ("taxi", "Taxi-out and engine ice shedding", ["taxi"], {}),
    ("to", "Takeoff", ["takeoff"], {}),
    ("crz", "Climb and cruise", ["climb_cruise"], {}),
    ("desc", "Descent preparation", ["descent_prep"], {}),
    ("app", "Approach", ["approach"], {}),
    ("ldg", "Landing and rollout", ["landing"], {}),
    ("aft", "After landing and taxi-in", ["after_landing"], {}),
    ("park", "Parking, securing and cold soak", ["parking"], {}),
    ("fail", "Failures and downgrades", ["failures"], {}),
    ("stn", "Stations and regional rules", ["station"], {}),
    ("oth", "Other related material", ["other"], {}),
]

DOC_RANK = [("OM-A", 0), ("FSI", 1), ("FSM", 1), ("OpRef", 2), ("FCOM1A", 3), ("FCOM PRO", 4), ("FCOM LIM", 5),
            ("FCOM", 5), ("FCTM", 6), ("QRH", 7), ("MEL", 8), ("OM-D", 9), ("SEPM", 10), ("Airport", 11), ("Jeppesen", 12)]


def esc(s):
    return html.escape(s, quote=False)


UNIT = r"(?:°\s?C|°\s?F|kts?|KIAS|ft|feet|nm|NM|km|min(?:utes?)?|sec(?:onds?)?|hours?|hrs?|mm|cm|kg|psi|%\s?N1|%|m|s|h)"
NUM_RE = re.compile(r"(?<![\w.\-/])([+\-−]?\d+(?:[.,]\d+)?(?:\s?(?:/|to)\s?[+\-−]?\d+(?:[.,]\d+)?)?\s?" + UNIT + r")(?![\w])")


def hl(s):
    """escape, highlight number+unit, keep line breaks"""
    s = esc(s.strip())
    s = NUM_RE.sub(lambda m: "<span class='num'>" + m.group(1) + "</span>", s)
    return s.replace("\n", "<br>")


def clean_ref(r):
    r = re.sub(r"FCOM \(Scoot A320/A321, 26 AUG 26\)", "FCOM (26 AUG 26)", r)
    r = re.sub(r"Ident\.? ?\S*?(\d{5,}\.\d+)? ?/ ?", "rev ", r)
    r = r.replace("A320 Operational References", "OpRef").replace("FCOM Vol 1A (OM-B)", "FCOM1A")
    r = r.replace("Scoot A320/A321 MEL", "MEL")
    return re.sub(r"\s+", " ", r).strip()


def group_title(x):
    r = x["ref"]
    if r.startswith("FCOM Vol 1A"):
        head = r.split("; Page")[0]
        m = re.findall(r"(\d\.\d+(?:\.\d+)*\s+[^;,]+)", head)
        return "FCOM1A " + (m[-1].strip() if m else head)
    if r.startswith("FCOM (Scoot"):
        t = re.sub(r"^FCOM \(.*?\)\s*", "", r)
        t = re.split(r",\s*Ident", t)[0]
        return "FCOM " + t.strip()
    if r.startswith("FCTM") or r.startswith("Referenced from FCTM"):
        t = re.split(r"\s*\(Ident|\.\s*pdf-p", r)[0]
        t = t.replace("Supplementary Procedures - Adverse Weather - ", "").replace("Referenced from ", "")
        return t.strip()
    if r.startswith("Scoot A320/A321 MEL"):
        parts = [p.strip() for p in r.split(",")]
        return "MEL " + (parts[1] if len(parts) > 1 else "")
    if r.startswith("A320 Operational References"):
        t = re.split(r",| \(", r)[0]
        return t.replace("A320 Operational References", "OpRef").strip()
    t = re.split(r",\s*Ident|,| \(|; ", r)[0]
    return t.strip()


def doc_rank(title):
    for k, v in DOC_RANK:
        if title.startswith(k):
            return v
    return 20


def expand_regs(seg):
    """registrations named in an applicability phrase -> list (fleet order)"""
    out = set()
    seg = seg.replace("9V-", "")
    for a, b in re.findall(r"\b((?:NC|TN|TR)[A-Z])\s?\.\.\s?((?:NC|TN|TR)[A-Z])\b", seg):
        if a[:2] == b[:2]:
            for c in range(ord(a[2]), ord(b[2]) + 1):
                out.add(a[:2] + chr(c))
    for a in re.findall(r"\b((?:NC|TN|TR)[A-Z])\b", seg):
        out.add(a)
    for g, lst in (("NC", NC), ("TN", TN), ("TR", TR)):
        if re.search(r"\b" + g + r"[\*x]", seg):
            out.update(lst)
    return [r for r in FLEET if r in out] + sorted(out - FLEET_SET)


def parse_ac(note):
    """-> (ac list or None, note without the applicability sentence).
    The applicability statement is the first sentence of the note. It may give several registration lists, one per
    variant ("... (Ident. .0001001); 9V-TNA (Ident. .0003001)"): the item then applies to the union of them."""
    if not note:
        return None, ""
    n = note.strip()
    m = re.match(r"(?:FLS section )?[Aa]pplicab(?:le|ility)(?: to)?:?\s*", n)
    if not m:
        return None, n
    body = n[m.end():]
    # end of the first sentence: a full stop followed by a new sentence, but not the stop inside "Ident."
    e = re.search(r"(?<!Ident)\.\s+(?=[A-Z(\[])|\.$", body)
    seg, rest = (body[:e.start()], body[e.end():].strip()) if e else (body, "")
    parens = re.findall(r"\(([^)]*)\)", seg)
    core = re.sub(r"\([^)]*\)", " ", seg)
    if re.match(r"\s*ALL\b", core):
        return None, rest
    if "except" in core:
        ex = set(expand_regs(core.split("except", 1)[1]))
        ac = [r for r in FLEET if r not in ex]
    else:
        ac = expand_regs(core)
        if not ac:  # CEO / NEO wording (company manuals)
            if " vs " in core or ("CEO" in core and "NEO" in core):
                return None, n
            if "CEO" in core:
                ac = list(TR)
            elif "A321" in core and "A320" not in core:
                ac = list(NC)
            elif "NEO" in core:
                ac = NC + TN
            else:
                return None, n
    extra = "; ".join(x.strip() for x in parens if x.strip() and not re.fullmatch(r"A320/A321", x.strip()))
    if set(FLEET) <= set(ac):
        return None, ((seg.strip() + ". ") if len(parens) > 1 else "") + rest
    if extra:
        rest = (extra + ". " + rest).strip()
    return ac, rest


def ac_label(ac):
    s = set(ac)
    parts, left = [], set(s)
    for g, lst in (("NCx", NC), ("TNx", TN), ("TRx", TR)):
        if set(lst) <= s:
            parts.append(g)
            left -= set(lst)
    rest = [r for r in ac if r in left]
    if len(rest) > 5:
        # compress per prefix as ranges
        segs = []
        for g, lst in (("NC", NC), ("TN", TN), ("TR", TR)):
            mine = [r for r in lst if r in left]
            if not mine:
                continue
            run = [mine[0]]
            runs = []
            for r in mine[1:]:
                if lst.index(r) == lst.index(run[-1]) + 1:
                    run.append(r)
                else:
                    runs.append(run); run = [r]
            runs.append(run)
            segs += [x[0] if len(x) == 1 else x[0] + "–" + x[-1][2] for x in runs]
        extra = [r for r in rest if r not in FLEET_SET]
        rest = segs + extra
    return " ".join(parts + rest)


VERIFY_RE = re.compile(r"verify|garbled|reconstruct|inferred|ambiguous|scrambled|not confirmed|unclear", re.I)


def load_overrides():
    op = os.path.join(SRC, "overrides.json")
    return json.load(open(op, encoding="utf-8")) if os.path.exists(op) else {}


def load_items():
    ov = load_overrides()
    ids = lambda k: set(ov.get(k, {}).get("ids", []))
    lvo_false, lvo_true, drop, gap = ids("lvo_false"), ids("lvo_true"), ids("drop"), ids("gap")
    ac_ov = {k: v for k, v in ov.get("ac", {}).items() if not k.startswith("_")}
    text_ov = {k: v for k, v in ov.get("text", {}).items() if not k.startswith("_")}
    items = []
    for f in sorted(glob.glob(os.path.join(SRC, "[A-Z]_*.json"))):
        letter = os.path.basename(f)[0]
        for i, x in enumerate(json.load(open(f, encoding="utf-8"))):
            x = dict(x)
            x["id"] = f"{letter}{i}"
            x["letter"] = letter
            x["lvo"] = bool(x.get("lvo"))
            # the OM-A cold-weather pass re-found some 12.19 items that the LVO pass owns
            if letter == "B" and x["ref"].startswith("OM-A 12.19"):
                continue
            if x["id"] in drop:
                continue
            if x["id"] in lvo_false:
                x["lvo"] = False
            if x["id"] in lvo_true:
                x["lvo"] = True
            if x["id"] in gap:
                x["topic"] = "XREF " + x["topic"]
            if x["id"] in ac_ov:
                x["ac_override"] = ac_ov[x["id"]]
            for f, v in text_ov.get(x["id"], {}).items():
                x[f] = v
            items.append(x)
    return items


def leaf(x):
    ac, note = parse_ac(x.get("note") or "")
    if x.get("ac_override"):
        ac = x["ac_override"]
    # FCTM and QRH (26 MAY 26) predate 9V-TNN / 9V-TNO and never list them. Where a list runs up to 9V-TNM (the newest
    # tail those revisions know), fail open and show the item for TNN / TNO too; narrower lists are left as printed
    if ac and x["ref"].startswith(("FCTM", "QRH", "Referenced from FCTM")) and not {"TNN", "TNO"} & set(ac) and "TNM" in ac:
        ac = [r for r in FLEET if r in set(ac) | {"TNN", "TNO"}] + [r for r in ac if r not in FLEET_SET]
        note = (note + " " if note else "") + "9V-TNN and 9V-TNO are not listed anywhere in this manual revision, so this item is shown for them unfiltered."
    if ac and set(FLEET) <= set(ac):
        ac = None
    t = "<b>" + esc(x["topic"].strip().rstrip(".")) + ".</b> " + hl(x["text"])
    flag = bool(VERIFY_RE.search(note))
    if flag:
        t += " <span class='tag warn'>verify vs PDF</span>"
    if note:
        t += "<span class='xn'>" + esc(note) + "</span>"
    n = {"t": t, "r": clean_ref(x["ref"]), "id": x["id"]}
    if x["lvo"]:
        n["lvo"] = True
    if ac:
        n["ac"] = ac
        n["acl"] = ac_label(ac)
    return n, flag


def merge_variants(leaves):
    """Leaves with identical text that differ only by aircraft list (the manuals repeat a block per airframe
    group) become one leaf carrying the union of the lists."""
    strip = lambda t: re.sub(r"<span class='xn'>.*?</span>", "", t)
    out, seen = [], {}
    for n in leaves:
        key = (strip(n["t"]), bool(n.get("lvo")))
        if n.get("ac") and key in seen and seen[key].get("ac"):
            m = seen[key]
            union = [r for r in FLEET if r in set(m["ac"]) | set(n["ac"])] + sorted((set(m["ac"]) | set(n["ac"])) - FLEET_SET)
            if set(FLEET) <= set(union):
                m.pop("ac", None); m.pop("acl", None)
            else:
                m["ac"] = union; m["acl"] = ac_label(union)
            m.setdefault("alias", []).append(n["id"])
            continue
        seen.setdefault(key, n)
        out.append(n)
    return out


def build():
    items = load_items()
    special = lambda x: x["topic"].strip().upper().split()[0].rstrip(":") if x["topic"].strip() else ""
    # commentary items (conflicts, cross-references) about low visibility subject matter sit behind the LVO box too
    lv = re.compile(r"\bLVO\b|\bLVP\b|LVTO|low[- ]visibility|\bCAT ?(II|III|2|3)\b|autoland|\bRVR\b|approach ban|take-?off minima", re.I)
    for x in items:
        if special(x) in ("CONFLICT", "XREF") and lv.search(x["text"] + " " + x["ref"]):
            x["lvo"] = True
    conflicts = [x for x in items if special(x) == "CONFLICT"]
    xrefs = [x for x in items if special(x) == "XREF"]
    normal = [x for x in items if special(x) not in ("CONFLICT", "XREF")]
    flagged = []
    B = []
    k = 0
    for key, title, phases, opt in BRANCHES:
        sel = [x for x in normal if x["phase"] in phases and ("lvo" not in opt or x["lvo"] == opt["lvo"])]
        if not sel:
            continue
        groups = OrderedDict()
        for x in sel:
            groups.setdefault(group_title(x), []).append(x)
        order = sorted(groups.items(), key=lambda kv: (doc_rank(kv[0]), sel.index(kv[1][0])))
        nodes = []
        for gt, xs in order:
            leaves = []
            for x in xs:
                n, flag = leaf(x)
                leaves.append(n)
                if flag:
                    flagged.append((x, title))
            leaves = merge_variants(leaves)
            if len(leaves) == 1:
                one = leaves[0]
                one["t"] = "<span class='src'>" + esc(gt) + "</span> " + one["t"]
                nodes.append(one)
            else:
                g = {"t": esc(gt), "c": leaves, "id": f"g-{key}-{len(nodes)}"}
                if all(l.get("lvo") for l in leaves):
                    g["lvo"] = True
                acs = [tuple(l.get("ac") or ()) for l in leaves]
                if acs[0] and all(a == acs[0] for a in acs):
                    g["ac"] = list(acs[0]); g["acl"] = leaves[0]["acl"]
                nodes.append(g)
        k += 1
        b = {"k": str(k), "key": key, "title": title, "nodes": nodes}
        if opt.get("lvo") or all(n.get("lvo") for n in nodes):
            b["lvo"] = True
            for n in nodes:  # branch already carries the flag
                pass
        B.append(b)

    def simple_branch(title, kind, xs, key):
        nonlocal k
        if not xs:
            return
        nodes = []
        for x in xs:
            t = hl(x["text"])
            note = (x.get("note") or "").strip()
            if note:
                t += "<span class='xn'>" + esc(note) + "</span>"
            n = {"t": t, "r": clean_ref(x["ref"]), "id": x["id"]}
            if x["lvo"]:
                n["lvo"] = True
            nodes.append(n)
        k += 1
        B.append({"k": str(k), "key": key, "title": title, "kind": kind, "nodes": nodes})

    simple_branch("Conflicts surfaced (not smoothed over)", "warn", conflicts, "conf")
    # The cross-reference notes are extraction bookkeeping (what was and was not read), not manual content:
    # they stay in src/ for the record but are not shown in the app.
    SHOW_XREF = False
    if SHOW_XREF:
        simple_branch("Cross-references and gaps (not in the extracted text)", "gap", xrefs, "xref")
    if flagged:
        k += 1
        nodes = []
        for x, bt in flagged:
            n = {"t": "<b>" + esc(x["topic"]) + ".</b> <a class='jump' href='#" + x["id"] + "'>open</a><span class='xn'>" + esc(parse_ac(x.get("note") or "")[1]) + "</span>",
                 "r": clean_ref(x["ref"])}
            if x["lvo"]:
                n["lvo"] = True
            nodes.append(n)
        B.append({"k": str(k), "key": "verify", "title": "Tables and passages to verify against the PDF", "kind": "gap", "nodes": nodes})

    pp = os.path.join(SRC, "probes.json")
    if os.path.exists(pp):
        k += 1
        nodes = []
        for p in json.load(open(pp, encoding="utf-8")):
            n = {"t": "<span class='q'>" + esc(p["q"]) + "</span>", "c": [{"t": hl(p["a"]), "r": p["r"]}]}
            if p.get("lvo"):
                n["lvo"] = True
            nodes.append(n)
        B.append({"k": str(k), "key": "probes", "title": "Examiner probes (command lens)", "kind": "ok", "nodes": nodes})

    hub = json.load(open(os.path.join(SRC, "hub.json"), encoding="utf-8"))
    tp = os.path.join(SRC, "timeline.json")
    T = json.load(open(tp, encoding="utf-8")) if os.path.exists(tp) else []
    ids = set()
    alias = {}
    def walk(ns):
        for n in ns:
            if n.get("id"): ids.add(n["id"])
            for a in n.pop("alias", []): alias[a] = n["id"]
            if n.get("c"): walk(n["c"])
    for b in B:
        ids.add("b" + b["k"]); walk(b["nodes"])
    # links to a leaf that was merged into its twin follow the twin
    def relink(ns):
        for n in ns:
            n["t"] = re.sub(r"href='#([A-Z]\d+)'", lambda m: "href='#" + alias.get(m.group(1), m.group(1)) + "'", n["t"])
            if n.get("c"): relink(n["c"])
    for b in B:
        relink(b["nodes"])
    keymap = {b["key"]: "b" + b["k"] for b in B}
    bad = []
    for s in T:
        if s.get("id") in keymap:
            s["id"] = keymap[s["id"]]
        if s.get("id") in alias:
            s["id"] = alias[s["id"]]
        if s.get("id") and s["id"] not in ids:
            bad.append(s["id"])
        if s.get("ac"):
            s["acl"] = ac_label(s["ac"])
        if "t" in s:
            s["t"] = hl(s["t"])
        if "s" in s:
            s["s"] = hl(s["s"])   # short line for the simplified checklist
    # a cold-weather step must never link to an LVO-only node: opening it would switch the LVO overlay on
    lvo_ids = set()
    def walk_lvo(ns, inh):
        for n in ns:
            l = inh or bool(n.get("lvo"))
            if l and n.get("id"): lvo_ids.add(n["id"])
            if n.get("c"): walk_lvo(n["c"], l)
    for b in B:
        if b.get("lvo"): lvo_ids.add("b" + b["k"])
        walk_lvo(b["nodes"], bool(b.get("lvo")))
    cross = [s["id"] for s in T if s.get("id") and not s.get("lvo") and s["id"] in lvo_ids]
    if cross:
        sys.exit("ERROR: non-LVO timeline steps link to LVO nodes: " + ", ".join(cross))
    def fix_links(txt):
        return re.sub(r"href='#key:(\w+)'", lambda m: "href='#" + keymap.get(m.group(1), m.group(1)) + "'", txt)
    CW = dict(hub)
    for f in ("intro", "thesis", "foot"):
        CW[f] = fix_links(CW[f])
    CW["fleet"] = [{"g": "A320ceo (9V-TRx)", "regs": TR}, {"g": "A320neo (9V-TNx)", "regs": TN}, {"g": "A321neo (9V-NCx)", "regs": NC}]
    CW["built"] = datetime.datetime.now().strftime("%d %b %Y %H:%M").upper()
    CW["B"] = B
    CW["T"] = T
    out = "// generated by build_data.py - do not edit by hand\nconst CW = " + json.dumps(CW, ensure_ascii=False, separators=(",", ":")) + ";\n"
    open(os.path.join(HERE, "data.js"), "w", encoding="utf-8", newline="\n").write(out)
    leaves = sum(1 for b in B for _ in iter_leaves(b["nodes"]))
    print(f"items {len(items)}  branches {len(B)}  leaves {leaves}  timeline {len(T)}  flagged {len(flagged)}  data.js {len(out)//1024} KB")
    for b in B:
        print(f"  {b['k']:>2} {'LVO ' if b.get('lvo') else '    '}{b['title']}: {sum(1 for _ in iter_leaves(b['nodes']))}")
    if bad:
        print("UNRESOLVED timeline ids:", bad)


def iter_leaves(ns):
    for n in ns:
        if n.get("c"):
            yield from iter_leaves(n["c"])
        else:
            yield n


if __name__ == "__main__":
    build()
